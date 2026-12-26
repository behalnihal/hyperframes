"""Local review evidence, publishing copy and explicitly selected deliverables."""

import html
import json
import re
import zipfile
from fractions import Fraction
from pathlib import Path

import numpy as np

from .media import audio, cover, frame, picture, probe
from .project import digest, encode, inspect_project, load, local, save

FIX = {
    "blank": "Check missing layers or declare a black hold/fade.",
    "freeze": "Check animation playback or declare a reading hold.",
    "jump": "Check the transform or mark a cut.",
    "flash": "Review this frame and both neighbors.",
    "missing narration": "Restore the narration stream and re-export.",
    "peak": "Reduce gain or master with more headroom.",
    "audio drift": "Check audio start, trim and export duration.",
    "silence": "Restore speech or mark an intentional gap.",
    "asset": "Restore the referenced file inside the project.",
    "duration": "Check the render range and frame count.",
}


def qa(video, out, config, project=None, extra=()):
    streams = probe(video)
    stream = streams["video"]
    fps = float(Fraction(stream["avg_frame_rate"]))
    if fps != float(Fraction(stream["r_frame_rate"])):
        raise ValueError("Use a constant frame rate for frame-indexed QA")
    out.mkdir(exist_ok=True, parents=True)
    scenes = []
    findings = []
    if project:
        try:
            manifest = inspect_project(project, config.get("requireVoice", True))
            scenes = manifest["scenes"]
            config = {
                "duration": manifest["duration"],
                "cuts": [s["start"] for s in scenes],
                **config,
            }
        except ValueError as error:
            findings.append(("asset", 0, 0, {"reason": str(error)}))
    count, visual, candidates = picture(video, fps, config)
    length = config.get("duration", count / fps)
    if abs(count - round(length * fps)) > 1:
        findings.append(
            ("duration", count - 1, count - 1, {"expected": length, "actual": count / fps})
        )
    sound, errors = (
        audio(video, streams, length, fps, config) if config.get("audio", True) else ({}, [])
    )
    findings += visual + errors + list(extra)
    prior = load(out / "report.json", {})
    previous = {row["id"]: row for row in prior.get("issues", [])}
    rows = []
    captured = set()

    def evidence(n):
        name = f"frame-{n}.jpg"
        if n not in captured:
            image = frame(video, n, fps)
            image.thumbnail((740, 740))
            image.save(out / name, quality=90)
            captured.add(n)
        return name

    for kind, a, b, metrics in findings:
        n = max(0, min(a, count - 1))
        scene = next(
            (s for s in reversed(scenes) if s["start"] <= n / fps < s["start"] + s["duration"]), {}
        )
        key = f"{kind}-{a}-{b}-{metrics.get('element', '')}"
        rows.append(
            {
                "id": key,
                "kind": kind,
                "first": a,
                "last": b,
                "seconds": round(a / fps, 5),
                "status": "outstanding" if previous.pop(key, None) else "new",
                "source": metrics.get("source", scene.get("source", video.name)),
                "severity": "review" if kind in ("jump", "freeze", "flash") else "error",
                "fix": metrics.get(
                    "fix", FIX.get(kind, "Review the indicated element and regenerate.")
                ),
                "metrics": metrics,
                "images": [evidence(j) for j in range(max(0, n - 1), min(count, n + 2))],
            }
        )
    covers = []
    fingerprints = []
    for index in candidates:
        if len(covers) >= config.get("covers", 3):
            break
        image = frame(video, index, fps)
        x = np.asarray(image.resize((32, 32)), dtype=float)
        if any(np.abs(x - y).mean() < 6 for y in fingerprints):
            continue
        fingerprints.append(x)
        name = f"cover-{index}.png"
        cover(image, out / name, config.get("cover", {}))
        covers.append({"frame": index, "file": name})
    report = {
        "video": video.name,
        "sha256": digest(video),
        "fps": fps,
        "frames": count,
        "audio": sound,
        "issues": rows,
        "fixed": list(previous),
        "covers": covers,
    }
    save(out / "report.json", report)
    esc = html.escape
    page = [
        '<!doctype html><meta charset="utf-8"><title>Export review</title>',
        "<style>body{max-width:920px;margin:3rem auto;background:#142033;color:#fff;font:16px system-ui}a{color:#7fe4c7} img{max-width:30%;max-height:360px}section{padding:1rem;border-top:1px solid #788}code{overflow-wrap:anywhere}</style>",
        f"<h1>{esc(video.name)}</h1>{count} frames · {fps:g} fps · {len(rows)} findings · {len(previous)} fixed",
        '<p><a href="report.json">JSON</a></p>',
        "".join(
            f'<a href="#issue{i}">{esc(row["kind"])} · {row["seconds"]}s</a><br>'
            for i, row in enumerate(rows)
        ),
    ]
    for i, r in enumerate(rows):
        page.append(
            f'<section id="issue{i}"><h2>{esc(r["kind"])} · {r["first"]}–{r["last"]}</h2>'
            f"{r['status']} · {r['severity']} · {esc(r['source'])}<p>{esc(r['fix'])}</p>"
            f"<code>{esc(json.dumps(r['metrics']))}</code><p>"
        )
        page.extend(f'<a href="{s}"><img src="{s}" alt="{s}"></a>' for s in r["images"])
        page.append("</section>")
    page.append("<h2>Resolved</h2>" + esc(", ".join(previous)) + "<h2>Cover choices</h2>")
    page.extend(
        f'<a href="{c["file"]}"><img alt="Frame {c["frame"]}" src="{c["file"]}"></a>'
        for c in covers
    )
    save(out / "index.html", "\n".join(page))
    return report


def metadata(root, path, config):
    scenes = inspect_project(root)
    copy = load(path, {})
    for field in ("title", "description", "tags"):
        copy.setdefault(
            field,
            config.get(field, config.get("script", "").split("\n")[0] if field == "title" else ""),
        )
    for field, limit in config.get("limits", {}).items():
        if len(copy[field]) > limit:
            raise ValueError(f"{field} exceeds {limit} characters")
    prior = {c["id"]: c for c in copy.get("chapters", [])}
    copy["chapters"] = []
    for scene in scenes["scenes"]:
        if not 0 <= scene["start"] < scenes["duration"]:
            raise ValueError("Chapter outside duration: " + scene["id"])
        key = scene["id"]
        copy["chapters"].append(
            {
                "id": key,
                "start": scene["start"],
                "title": prior.get(key, {}).get("title", scene["label"]),
            }
        )
    save(path, copy)
    return copy


def package(root, plan, output):
    """A reviewed plan pins every input. Never walk an export folder."""
    if not plan.get("revision") or not plan.get("files"):
        raise ValueError("Require a revision and explicit files with SHA-256 checksums")
    if output.exists():
        raise ValueError("Choose a new archive name")
    entries = {}
    for name, checksum in plan["files"].items():
        p = local(root, name)
        if (
            p.suffix.lower()
            not in {
                ".mp4",
                ".mov",
                ".webm",
                ".srt",
                ".vtt",
                ".png",
                ".jpg",
                ".wav",
                ".txt",
                ".md",
                ".json",
            }
            or re.search(r"(?i)secret|credential|token|password|(?:^|/)\.|^manifest\.json$", name)
            or p.relative_to(root).as_posix() != name
        ):
            raise ValueError("Disallowed deliverable: " + name)
        if not p.is_file() or digest(p) != checksum:
            raise ValueError("Missing or stale: " + name)
        entries[name] = p
    import hashlib
    import tempfile

    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        archive = Path(folder) / "delivery.zip"
        with zipfile.ZipFile(archive, "x") as z:
            z.writestr(
                "manifest.json", encode({"revision": plan["revision"], "files": plan["files"]})
            )
            for name, p in entries.items():
                z.write(p, name)
        with zipfile.ZipFile(archive) as z:
            for name, checksum in plan["files"].items():
                with z.open(name) as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != checksum:
                        raise ValueError("File changed during packaging: " + name)
        import os

        os.link(archive, output)
    return {
        "ready": True,
        "revision": plan["revision"],
        "files": list(entries),
        "sha256": digest(output),
    }
