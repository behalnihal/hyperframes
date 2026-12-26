"""Rebuild one variant from its inputs. Compare decoded content, ignoring MP4 metadata."""

import hashlib

from .episode import build, episode
from .media import FF
from .project import encode, load, lock, run, save


def decoded(video):
    # Framehash includes the stream index, timestamps, duration, size and decoded content hash.
    rows = run(*FF, "-i", video, "-map", "0:v:0", "-map", "0:a:0", "-f", "framehash", "-")
    streams = {}
    for index, name in enumerate(("video", "audio")):
        lines = [row for row in rows.splitlines() if row.startswith(f"{index},")]
        if not lines:
            raise ValueError(f"No decoded {name} in {video}")
        streams[name] = {
            "frames": len(lines),
            "sha256": hashlib.sha256("\n".join(lines).encode()).hexdigest(),
        }
    return streams


def reproduce(spec, out, reference=None, only=None):
    if out.exists():
        raise ValueError("Use a new output directory for each reproduction")
    expected = load(reference) if reference else None
    if reference and (not isinstance(expected, dict) or expected.get("schema") != 1):
        raise ValueError("Expected a schema 1 reproduction report")
    if expected and not all(
        key in expected for key in ("variant", "revision", "environment", "decoded")
    ):
        raise ValueError("Incomplete reproduction report")
    if not only and len(episode(spec).get("variants") or {}) > 1:
        raise ValueError("Select one variant with --only")
    result = build(spec, out, only=only)
    name, status = next(iter(result.items()))
    if status != "built":
        raise ValueError(encode(result))
    project = out / name
    pin = project / "reel.lock.json"
    revision = load(out / ".reel-local" / f"{name}.json")["revision"]
    if expected:
        if expected["variant"] != name or expected["revision"] != revision:
            raise ValueError("Variant or generated inputs differ from the reference")
        save(pin, expected["environment"])
    lock(project)
    result = build(spec, out, render=True, only=name)
    if result[name] != "rendered":
        raise ValueError(encode(result))
    report = {
        "schema": 1,
        "variant": name,
        "revision": revision,
        "environment": load(pin),
        "decoded": decoded(out / f"{name}.mp4"),
    }
    save(out / "reproduction.json", report)
    if expected:
        changed = [
            name
            for name, data in report["decoded"].items()
            if expected["decoded"].get(name) != data
        ]
        return {**report, "changedStreams": changed}, bool(changed)
    return report, False
