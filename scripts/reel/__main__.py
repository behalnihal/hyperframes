"""Run with python3 -m scripts.reel --help from the repository."""

import argparse
import subprocess
import sys
import wave
from pathlib import Path

from . import delivery, episode, media, project, speech, visual
from .project import encode, load, save


def parser():
    cli = argparse.ArgumentParser(prog="python3 -m scripts.reel")
    commands = cli.add_subparsers(dest="command", required=True)

    def add(key, help_text, fields, flags=""):
        cmd = commands.add_parser(key, help=help_text)
        for field in fields.split():
            cmd.add_argument(field, type=int if field == "number" else Path)
        for flag in flags.split():
            if flag in (
                "render",
                "renderer",
                "apply",
                "approve",
                "upgrade",
                "voice",
                "strict",
                "preview",
            ):
                cmd.add_argument("--" + flag, action="store_true")
            else:
                cmd.add_argument("--" + flag, type=str if flag == "only" else Path)
        return cmd

    add(
        "build",
        "Generate portable Studio projects and optionally export variants",
        "spec out",
        "render only",
    )
    add(
        "reproduce",
        "Rebuild a variant and compare all decoded frames and audio",
        "spec out",
        "reference only",
    )
    add("refresh", "Reconcile Studio edits with regenerated HTML", "project base new", "resolution")
    add("check", "Validate local dependencies", "project", "voice renderer")
    add("migrate", "Record the current timeline without changing HTML", "project")
    add("lock", "Check or explicitly upgrade the renderer lock", "project", "upgrade")
    add("undo", "Undo the last recorded transaction", "project")
    add("metadata", "Refresh editable publishing copy and chapters", "project out", "config")
    add("capture", "Collect snapshots and element boxes", "project out", "config")
    add(
        "baseline",
        "Review a previously captured sample set",
        "samples out",
        "approve config strict",
    )
    add("parity", "Compare rendered and captured frames", "samples video out", "config strict")
    add(
        "qa",
        "Scan video and audio and build an evidence report",
        "video out",
        "config project samples captions strict",
    )
    add("cover", "Export a selected frame as a cover", "video number out", "config")
    add("package", "Validate and archive requested deliverables", "project plan out")
    add("master", "Preview or apply loudness normalization", "video out", "preview config")
    add(
        "pronounce",
        "Prepare speech text without changing display spelling",
        "script out",
        "config listen",
    )
    add("align", "Resolve phrase markers against word times", "words events", "out")
    add("replace", "Preview or apply updated voice and timing.json", "project audio words", "apply")
    add("pauses", "Preview or write generated-take gaps", "audio words config", "out")
    add("captions", "Check subtitles against alignment", "words subtitles", "config out strict")
    return cli


def execute(a):
    cmd = a.command
    cfg = load(a.config) if getattr(a, "config", None) else {}
    if cmd == "build":
        r = episode.build(a.spec, a.out, a.render, a.only)
        return r, any(isinstance(x, dict) for x in r.values())
    if cmd == "reproduce":
        from .reproduce import reproduce

        return reproduce(a.spec, a.out, a.reference, a.only)
    if cmd == "check":
        r = project.inspect_project(a.project, a.voice)
        stored = project.compatible(a.project)
        if stored.get("assets") is not None and stored["assets"] != r["assets"]:
            changed = [
                name
                for name in sorted(stored["assets"].keys() | r["assets"].keys())
                if stored["assets"].get(name) != r["assets"].get(name)
            ]
            raise ValueError(
                f"Asset hashes changed: {changed}. Review before refreshing the manifest."
            )
        if a.renderer:
            import json

            if (a.project / "reel.lock.json").exists():
                project.lock(a.project)
            check = subprocess.run(
                ["node", project.CLI, "check", a.project, "--no-proxy", "--json"],
                check=False,
                capture_output=True,
                text=True,
            )
            if not check.stdout:
                raise ValueError(check.stderr or "Renderer returned no report")
            info = json.loads(check.stdout)
            r["renderer"] = {k: info.get(k) for k in ("browserSkipped", "lint", "runtime", "audio")}
            return r, check.returncode != 0 or info.get("browserSkipped", True) or not info["ok"]
        return r, False
    if cmd in ("undo", "migrate"):
        return getattr(project, cmd)(a.project), False
    if cmd == "lock":
        return project.lock(a.project, a.upgrade), False
    if cmd == "refresh":
        return project.refresh(a.project, a.base, a.new, a.resolution), False
    if cmd == "metadata":
        return delivery.metadata(a.project, a.out, cfg), False
    if cmd == "capture":
        return visual.capture(a.project, a.out, cfg), False
    if cmd == "parity":
        r = visual.parity(load(a.samples), a.video, a.out, cfg)
        return r, a.strict and any(not row["pass"] for row in r)
    if cmd == "baseline":
        data = load(a.samples)
        r = media.baseline(
            a.out,
            [Path(f["path"]) for f in data["frames"]],
            [f["key"] for f in data["frames"]],
            {"fps": data["fps"], **data["environment"]},
            a.approve,
            cfg.get("maxFraction", 0),
        )
        return r, a.strict and not a.approve and any(row["status"] != "pass" for row in r.values())
    if cmd == "qa":
        from fractions import Fraction

        fps = float(Fraction(media.probe(a.video)["video"]["avg_frame_rate"]))
        more = []
        if a.samples:
            samples = load(a.samples)
            if abs(samples["fps"] - fps) > 0.001:
                raise ValueError("Use matching sample and export frame rates")
            more += visual.layout(samples["frames"], fps, cfg)
        if a.captions:
            for row in load(a.captions):
                more.append(
                    (
                        row["kind"],
                        round(row["time"] * fps),
                        round(row["end"] * fps),
                        {**row, "element": row["text"]},
                    )
                )
        report = delivery.qa(a.video, a.out, cfg, a.project, more)
        return report, a.strict and bool(report["issues"])
    if cmd == "cover":
        from fractions import Fraction

        fps = float(Fraction(media.probe(a.video)["video"]["avg_frame_rate"]))
        if a.out.exists():
            raise ValueError("Choose a new cover filename")
        media.cover(media.frame(a.video, a.number, fps), a.out, cfg)
        return str(a.out), False
    if cmd == "package":
        return delivery.package(a.project, load(a.plan), a.out), False
    if cmd == "master":
        r = media.master(a.video, a.out, {**cfg, "preview": a.preview})
        return r, "warning" in r
    if cmd == "pronounce":
        r = speech.pronounce(a.script.read_text(), cfg)
        if a.listen and not r["warnings"]:
            if a.listen.exists() or a.listen.suffix.lower() != ".aiff":
                raise ValueError("Choose a new .aiff file for the local speech preview")
            subprocess.run(
                ["say", "-o", a.listen, "-f", "-"], input=r["speech"], text=True, check=True
            )
            if float(media.probe(a.listen)["audio"]["duration"]) <= 0:
                raise ValueError(
                    "Empty system speech preview. Check that a local voice is available."
                )
        save(a.out, r)
        return r, bool(r["warnings"])
    if cmd == "align":
        r = speech.align(load(a.words), load(a.events))
        if a.out:
            save(a.out, r)
        return r, bool(r["unresolved"])
    if cmd == "replace":
        r = speech.replace_take(a.project, a.audio, load(a.words), a.apply)
        return r, bool(r["unresolved"])
    if cmd == "pauses":
        if a.out and a.out.with_suffix(".timing.json").exists():
            raise ValueError("Timing output already exists")
        r = speech.pauses(a.audio, load(a.words), cfg, a.out)
        if a.out:
            save(a.out.with_suffix(".timing.json"), r)
        return r, bool(r["unresolved"])
    if cmd == "captions":
        cs = speech.srt(a.subtitles.read_text(encoding="utf-8-sig"))
        r = speech.check_captions(load(a.words), cs, cfg)
        if a.out:
            save(a.out, r)
        return r, a.strict and bool(r)
    raise ValueError("Unknown command")


def main():
    args = parser().parse_args()
    try:
        for key, value in vars(args).items():
            if isinstance(value, Path) and key not in ("out", "listen") and not value.exists():
                raise ValueError(f"{key}: missing {value}")
        result, failed = execute(args)
        print(encode(result), end="")
        return int(failed)
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
        wave.Error,
    ) as exc:
        print(f"{args.command}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
