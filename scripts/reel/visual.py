"""Review captured, painted element boxes and the corresponding encoded frames."""

import itertools
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image

from .media import compare, frame, probe
from .project import CLI, ROOT, environment, inspect_project, load, lock, save

PROFILES = load(ROOT / "packages/studio/src/components/editor/platformMargins.json")


def margins(config):
    edges = config.get("insets") or PROFILES[config.get("platform", "Shorts")]
    if len(edges) != 4 or not all(0 <= i <= 45 for i in edges):
        raise ValueError("Expected top, right, bottom, left percentages in 0–45")
    return [i / 100 for i in edges]


def layout(frames, fps, config):
    top, right, bottom, left = margins(config)
    findings = []
    recent = {}

    def issue(kind, key, metrics, fix):
        if key in config.get("ignore", {}).get(kind, []):
            return
        pair = (kind, key)
        if pair in recent and findings[recent[pair]][2] == number - 1:
            findings[recent[pair]][2] = number
        else:
            recent[pair] = len(findings)
            findings.append([kind, number, number, {"element": key, "fix": fix, **metrics}])

    for sample in frames:
        number = round(sample["time"] * fps)
        items = [
            e
            for e in sample["elements"]
            if (
                e["kind"] == "text"
                or (e["kind"] == "media" and e["selector"] in config.get("keyMedia", []))
            )
        ]
        w, h = sample["width"], sample["height"]
        pixels = Image.open(sample["path"]).convert("RGB") if sample.get("path") else None
        for el in items:
            x, y, r, b = el["box"]
            name = el["selector"]
            if x < left or r > 1 - right or y < top or b > 1 - bottom:
                dx = round(w * (left - x if x < left else min(0, 1 - right - r)))
                dy = round(h * (top - y if y < top else min(0, 1 - bottom - b)))
                issue(
                    "unsafe",
                    name,
                    {"box": el["box"], "deltaPx": [dx, dy]},
                    f"Move by ({dx}, {dy}) px. Shrink elements wider or taller than the safe area.",
                )
            if el["kind"] != "text":
                continue
            size = min((b - y) * h, el.get("fontSizePx", h))
            characters = el.get("longestLine") or len(el["label"] or "")
            if size < config.get("minHeight", 32):
                issue(
                    "small text",
                    name,
                    {"heightPx": round(size, 1), "minimum": config.get("minHeight", 32)},
                    "Increase the painted text height.",
                )
            if characters > config.get("maxChars", 60):
                issue(
                    "long text",
                    name,
                    {"characters": characters, "limit": config.get("maxChars", 60)},
                    "Split the text into shorter labels.",
                )
            if pixels and size >= 1 and (r - x) * w >= 1:
                crop = np.array(pixels.crop((int(w * x), int(h * y), int(w * r), int(h * b)))) / 255
                lin = np.where(crop <= 0.04045, crop / 12.92, ((crop + 0.055) / 1.055) ** 2.4)
                p, q = np.percentile(lin @ [0.2126, 0.7152, 0.0722], [2, 98])
                contrast = float((q + 0.05) / (p + 0.05))
                if contrast < config.get("minContrast", 3):
                    issue(
                        "low contrast",
                        name,
                        {
                            "localContrast": round(contrast, 2),
                            "minimum": config.get("minContrast", 3),
                        },
                        "Add a backplate or change text color. Check the sampled pixels.",
                    )
        for a, b in itertools.combinations(items, 2):
            first, second = sorted([a["selector"], b["selector"]])
            if [first, second] in config.get("allowOverlap", []) or first == second:
                continue
            x, y, r, d = a["box"]
            xx, yy, rr, dd = b["box"]
            width = min(r, rr) - max(x, xx)
            height = min(d, dd) - max(y, yy)
            if min(width * w, height * h) > config.get("overlapPx", 2):
                issue(
                    "collision",
                    first + " + " + second,
                    {"overlapPx": [round(width * w), round(height * h)]},
                    "Separate the layers or declare this pair intentional.",
                )
    return findings


def capture(project, out, config):
    manifest = inspect_project(project)
    if (project / "reel.lock.json").exists():
        lock(project)
    fps = config.get("fps", 30)
    scenes = manifest["scenes"]
    indices = {round(t * fps) for t in config.get("times", [])}
    if not indices:
        for scene in scenes:
            start = round(scene["start"] * fps)
            indices.update([start, start + round(scene["duration"] * fps / 2)])
    for a, b in config.get("intervals", []):
        indices.update(range(round(a * fps), round(b * fps) + 1))
    indices = sorted(i for i in indices if 0 <= i < manifest["duration"] * fps)
    if not indices:
        raise ValueError("No samples in range")
    out.mkdir(parents=True, exist_ok=True)
    samples = []
    for i in range(0, len(indices), 48):
        temp = Path(tempfile.mkdtemp(dir=out))
        times = ",".join(str(n / fps) for n in indices[i : i + 48])
        subprocess.run(
            [
                "node",
                CLI,
                "snapshot",
                project,
                "--no-end",
                "--at",
                times,
                "-o",
                temp / "frames",
                "--elements",
                temp / "elements.json",
                "--json",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        batch = load(temp / "elements.json")["frames"]
        if [round(row["time"] * fps) for row in batch] != indices[i : i + 48]:
            raise ValueError("Snapshot count or timestamps differ from the requested frames")
        for row in batch:
            scene = next(s for s in reversed(scenes) if s["start"] <= row["time"] + 1e-6)
            row["key"] = (
                scene["id"] + "@" + str(round(row["time"] * fps) - round(scene["start"] * fps))
            )
        samples += batch
    result = {
        "frames": samples,
        "fps": fps,
        "environment": environment(project) if (project / "reel.lock.json").exists() else {},
    }
    save(out / "samples.json", result)
    return result


def parity(samples, video, out, config):
    fps = float(Fraction(probe(video)["video"]["avg_frame_rate"]))
    if abs(fps - samples["fps"]) > 0.001:
        raise ValueError("Capture and video FPS must match")
    out.mkdir(parents=True, exist_ok=True)
    result = []
    for row in samples["frames"]:
        n = round(row["time"] * fps)
        image = Image.open(row["path"]).convert("RGB")
        metrics = compare(
            image, frame(video, n, fps), out / f"frame-{n}", config.get("pixelTolerance", 24)
        )
        result.append(
            {
                "frame": n,
                "diff": f"frame-{n}.diff.png",
                "pair": f"frame-{n}.pair.png",
                "pass": metrics["fraction"] <= config.get("maxFraction", 0.005),
                **metrics,
            }
        )
    save(out / "parity.json", result)
    return result
