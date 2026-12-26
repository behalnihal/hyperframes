"""Frame-indexed delivery checks for constant-frame-rate exports."""

import json
import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .project import digest, load, run, save

FF = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror"]


def probe(video):
    streams = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", video))[
        "streams"
    ]
    return {s["codec_type"]: s for s in streams}


def frame(video, number, fps):
    # Seek near the frame, then decode through the exact requested index.
    start = int(max(0, number // fps - 1))
    if abs(start * fps - round(start * fps)) > 1e-6:
        start = 0
    import io

    data = subprocess.check_output(
        [
            *FF,
            "-ss",
            str(start),
            "-i",
            video,
            "-vf",
            f"select=eq(n\\,{number - round(start * fps)})",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-c:v",
            "png",
            "-",
        ]
    )
    return Image.open(io.BytesIO(data)).convert("RGB")


def inside(t, spans):
    return any(start <= t < end for start, end in spans)


def grouped(mask):
    edges = np.diff(np.r_[False, mask, False].astype(int))
    return zip(np.flatnonzero(edges == 1).tolist(), (np.flatnonzero(edges == -1) - 1).tolist())


def picture(video, fps, config):
    width, height = 144, 144
    proc = subprocess.Popen(
        [
            *FF,
            "-i",
            video,
            "-an",
            "-vf",
            f"scale={width}:{height},format=gray",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
    )
    dark, change, detail, flashes = [], [], [], []
    previous = older = None
    try:
        while raw := proc.stdout.read(width * height):
            image = np.frombuffer(raw, dtype=np.uint8).reshape(height, width).astype(np.float32)
            dark.append(
                np.mean(image <= config.get("blackLevel", 16)) >= config.get("blackFraction", 0.98)
            )
            change.append(float(np.abs(image - previous).mean()) if previous is not None else 0)
            detail.append(float(np.abs(np.diff(image, axis=1)).mean() + image.std() / 10))
            if (
                older is not None
                and min(change[-2:]) > config.get("flash", 35)
                and np.abs(image - older).mean() < 6
            ):
                flashes.append(len(change) - 2)
            older, previous = previous, image
    finally:
        proc.stdout.close()
        if proc.wait() != 0:
            raise ValueError("Video decode failed. Check the encoded file.")
    if not change:
        raise ValueError("Empty video")
    cuts = config.get("cuts", [])
    holds = config.get("holds", [])
    issues = []
    for kind, mask, exceptions, minimum in [
        ("blank", dark, config.get("black", []) + config.get("fades", []), 1),
        (
            "freeze",
            np.array(change) < config.get("still", 0.08),
            holds,
            math.ceil(config.get("freezeSeconds", 1.5) * fps),
        ),
        ("jump", np.array(change) > config.get("jump", 22), config.get("transitions", []), 1),
    ]:
        for i in range(len(mask)):
            if inside(i / fps, exceptions) or (
                kind == "jump"
                and (
                    i in flashes
                    or i - 1 in flashes
                    or any(abs(round(t * fps) - i) <= 1 for t in cuts)
                )
            ):
                mask[i] = False
        for a, b in grouped(mask):
            if b - a + 1 >= minimum:
                issues.append(
                    (kind, a, b, {"frames": b - a + 1, "meanPixelChange": round(change[a], 3)})
                )
    for i in flashes:
        if not inside(i / fps, config.get("transitions", [])) and not any(
            abs(t * fps - i) <= 1 for t in cuts
        ):
            issues.append(("flash", i, i, {"meanPixelChange": round(change[i], 3)}))
    choices = []
    for i in sorted(range(len(change)), key=lambda n: -detail[n]):
        if (
            dark[i]
            or detail[i] < 1
            or i in flashes
            or inside(i / fps, config.get("transitions", []))
        ):
            continue
        if max(change[max(0, i - 2) : i + 3]) > 8 or any(
            abs(t * fps - i) < fps * 0.35 for t in cuts
        ):
            continue
        if all(abs(i - j) > fps * config.get("separation", 1) for j in choices):
            choices.append(i)
        if len(choices) >= 15:
            break
    return len(change), issues, choices


def loudness(path, target=-14, peak=-1.5):
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-i",
            path,
            "-vn",
            "-af",
            f"loudnorm=I={target}:TP={peak}:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    m = json.loads(result.stderr[result.stderr.rindex("{") : result.stderr.rindex("}") + 1])
    return {
        key: float(value) if math.isfinite(float(value)) else None
        for key, value in m.items()
        if key != "normalization_type"
    }


def master(source, output, config):
    target, peak = config.get("lufs", -14), config.get("truePeak", -1.5)
    before = loudness(source, target, peak)
    if before["input_i"] is None:
        raise ValueError("Silent source. Loudness target unreachable.")
    gain = min(target - before["input_i"], peak - before["input_tp"])
    result = {"before": before, "previewGainDb": round(gain, 2), "target": target, "peak": peak}
    if config.get("preview"):
        return result
    if output.exists():
        raise ValueError("Choose a new output to retain the existing mix")
    settings = f"loudnorm=I={target}:TP={peak}:LRA=11:linear=true"
    for key, field in [("I", "i"), ("TP", "tp"), ("LRA", "lra"), ("thresh", "thresh")]:
        settings += f":measured_{key}={before['input_' + field]}"
    settings += f":offset={before['target_offset']}"
    subprocess.run(
        [*FF, "-n", "-i", source, "-c:v", "copy", "-af", settings, "-ar", "48000", output],
        check=True,
    )
    after = loudness(output, target, peak)
    result["after"] = after
    if after["input_i"] is None or abs(after["input_i"] - target) > 0.5 or after["input_tp"] > peak:
        result["warning"] = (
            "Encoded result outside profile. Adjust target or allow more peak headroom."
        )
    return result


def audio(video, streams, duration, fps, config):
    if "audio" not in streams:
        return {}, [("missing narration", 0, 0, {"audioStreams": 0})]
    stream = streams["audio"]
    start = float(stream.get("start_time", 0))
    end = start + float(stream["duration"])
    issues = []
    for t, err in [(start, start), (end, end - duration)]:
        if abs(err) > config.get("drift", 1 / fps):
            issues.append(
                (
                    "audio drift",
                    max(0, round(t * fps) - 1),
                    max(0, round(t * fps) - 1),
                    {"offsetSeconds": round(err, 5)},
                )
            )
    values = loudness(video)
    peak = config.get("truePeak", -1)
    pcm = np.frombuffer(
        subprocess.check_output(
            [*FF, "-i", video, "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]
        ),
        dtype=np.float32,
    )
    if values["input_tp"] is None or not pcm.size:
        issues.append(("missing narration", 0, 0, {"LUFS": None}))
        return values, issues
    if config.get("referenceMix"):
        issues += mix_difference(config["referenceMix"], pcm, start, fps, config)
    if values["input_tp"] > peak:
        n = round((start + np.abs(pcm).argmax().item() / 48000) * fps)
        issues.append(("peak", n, n, {"dBTP": values["input_tp"], "limit": peak}))
    step = 480
    blocks = pcm[: len(pcm) // step * step].reshape(-1, step)
    quiet = np.mean(blocks**2, axis=1) < 10 ** (config.get("silenceDb", -48) / 10)
    for a, b in config.get("silence", []):
        quiet[max(0, round((a - start) * 100)) : max(0, round((b - start) * 100))] = False
    for a, b in grouped(quiet):
        if b - a + 1 >= config.get("silenceSeconds", 1) * 100:
            issues.append(
                (
                    "silence",
                    round((start + a / 100) * fps),
                    round((start + (b + 1) / 100) * fps) - 1,
                    {"seconds": (b - a + 1) / 100},
                )
            )
    return values, issues


def cover(image, out, config):
    width, height = config.get("size", image.size)
    result = ImageOps.fit(image, (width, height), centering=tuple(config.get("center", [0.5, 0.5])))
    if config.get("title"):
        draw = ImageDraw.Draw(result)
        font = ImageFont.truetype(config["font"], config.get("fontSize", width // 14))
        draw.text(
            (width / 2, height * 0.15),
            config["title"],
            font=font,
            anchor="mm",
            stroke_width=3,
            stroke_fill="black",
            fill="white",
        )
    result.save(out)


def compare(a, b, out, tolerance=12):
    if a.size != b.size:
        raise ValueError("Compare frames at identical resolution")
    error = np.abs(np.asarray(a, dtype=np.int16) - np.asarray(b, dtype=np.int16))
    mask = error.max(axis=2) > tolerance
    pair = Image.new("RGB", (a.width * 2, a.height))
    pair.paste(a)
    pair.paste(b, (a.width, 0))
    pair.save(out.with_suffix(".pair.png"))
    overlay = Image.blend(a, Image.new("RGB", a.size), 0.55)
    overlay.paste((255, 36, 87), (0, 0, *a.size), Image.fromarray(mask))
    overlay.save(out.with_suffix(".diff.png"))
    return {
        "changedPixels": int(mask.sum()),
        "fraction": float(mask.mean()),
        "mae": float(error.mean()),
    }


def baseline(folder, images, labels, settings, approve=False, limit=0):
    """Keys are scene ID + relative frame. Paths never come from those labels."""
    folder.mkdir(parents=True, exist_ok=True)
    current = load(folder / "approved.json")
    if len(set(labels)) != len(images) or len(labels) != len(images):
        raise ValueError("Provide a unique scene and relative frame per image")
    if approve:
        import tempfile

        path = Path(tempfile.mkdtemp(dir=folder))
        records = {}
        for i, (key, src) in enumerate(zip(labels, images)):
            name = f"{i}.png"
            Image.open(src).convert("RGB").save(path / name)
            records[key] = {"image": name, "sha256": digest(path / name)}
        save(
            path / "reference.json", {"frames": records, "settings": settings, "previous": current}
        )
        save(folder / "approved.json", json.dumps(path.name))
        return {"approved": path.name, "previous": current}
    if not current:
        raise ValueError("No approved reference. Inspect images first and use --approve")
    from .project import local

    path = local(folder, current)
    data = load(path / "reference.json")
    result = {}
    for i, (key, src) in enumerate(zip(labels, images)):
        entry = data["frames"].get(key)
        if not entry:
            result[key] = {"status": "new"}
            continue
        ref = local(path, entry["image"])
        if digest(ref) != entry["sha256"]:
            raise ValueError("Damaged baseline")
        metrics = compare(
            Image.open(ref).convert("RGB"), Image.open(src).convert("RGB"), folder / f"sample-{i}"
        )
        result[key] = {
            **metrics,
            "status": "changed" if metrics["fraction"] > limit else "pass",
            "diff": f"sample-{i}.diff.png",
        }
    for key in data["frames"].keys() - result.keys():
        result[key] = {"status": "removed"}
    save(
        folder / "comparison.json",
        {"settingsChanged": settings != data["settings"], "frames": result},
    )
    return result


def mix_difference(reference, delivered, start, fps, config):
    """Compare 50 ms energy envelopes after compensating for global mastering gain."""
    raw = np.frombuffer(
        subprocess.check_output(
            [*FF, "-i", reference, "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]
        ),
        dtype=np.float32,
    )
    offset = round(start * 48000)
    delivered = np.pad(delivered[max(0, -offset) :], (max(0, offset), 0))
    samples = round(math.ceil(max(len(raw), len(delivered)) / 2400)) * 2400

    def levels(x):
        blocks = np.pad(x, (0, samples - len(x))).reshape(-1, 2400)
        return 10 * np.log10(np.maximum(np.mean(blocks**2, axis=1), 1e-10))

    original, actual = map(levels, (raw, delivered))
    active = (original > -45) & (actual > -45)
    bias = float(np.median(actual[active] - original[active])) if active.any() else 0
    diff = np.abs(actual - original - bias)
    mask = (diff > config.get("mixToleranceDb", 10)) & ((original > -45) | (actual > -45))
    for a, b in config.get("silence", []):
        mask[max(0, round(a * 20)) : max(0, round(b * 20))] = False
    return [
        (
            "mix mismatch",
            round(a * fps / 20),
            round((b + 1) * fps / 20) - 1,
            {
                "maxDifferenceDb": round(float(diff[a : b + 1].max()), 2),
                "gainDb": round(bias, 2),
                "fix": "Compare the delivered speech and effects with the reference mix.",
            },
        )
        for a, b in grouped(mask)
        if b - a + 1 >= config.get("mixWindows", 3)
    ]
