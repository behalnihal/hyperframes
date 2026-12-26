"""Compile a versioned episode to portable HTML. Never import episode build scripts."""

import hashlib
import re
import subprocess
import tempfile
import wave
from html import escape
from pathlib import Path

from .components import COMPONENTS, VERSION, card
from .media import probe
from .project import CLI, digest, encode, inspect_project, load, local, migrate, save
from .speech import align, effect, pronounce, srt, subtitles
from .visual import margins

PACKS = load(Path(__file__).with_name("packs.json"))
FORMATS = {"portrait": (1080, 1920), "landscape": (1920, 1080), "square": (1080, 1080)}


def episode(source):
    config = load(source)
    if "beats" not in config:
        return config
    root = source.parent
    timing = load(root / "frames.json")
    starts = timing["card_starts"]
    if len(config["beats"]) != len(starts) + 2:
        raise ValueError("beats: expected intro, one beat per card, and outro")
    outro = next((time for label, time in timing["frames"] if label.startswith("Band")), None)
    if not outro:
        raise ValueError("frames: provide an outro time")
    return {
        "title": config["topic"],
        "duration": timing["duration"],
        "voice": "voice.wav",
        "words": "words.json",
        "captions": "out/captions.srt",
        "style": config["style"],
        "font": "assets/fonts/inter.woff2",
        "gsap": "assets/gsap.min.js",
        "scenes": [
            {
                "id": f"beat-{i:02}",
                "start": start,
                "body": beat["line"],
                "title": config["topic"]
                if i == 0
                else beat["visual"].split(": ", 1)[-1]
                if i <= len(starts)
                else "Your score",
            }
            for i, (start, beat) in enumerate(zip([0, *starts, outro], config["beats"]))
        ],
    }


def validate(config, base):
    if config.get("components", VERSION) not in COMPONENTS:
        raise ValueError(f"components: install pinned version {config['components']}")
    name = config.get("style", "cards")
    if name not in PACKS:
        raise ValueError("style: choose " + ", ".join(PACKS))
    for key in ("voice", "gsap", "font"):
        if not config.get(key) or not local(base, config[key]).is_file():
            raise ValueError(f"{key}: supply a local {key} file")
    if local(base, config["font"]).read_bytes()[:4] not in (
        b"wOFF",
        b"wOF2",
        b"OTTO",
        b"\x00\x01\x00\x00",
    ):
        raise ValueError("font: expected a WOFF, TTF or OTF file")
    if config.get("format", "portrait") not in FORMATS:
        raise ValueError("format: choose " + ", ".join(FORMATS))
    if not config.get("scenes") or config.get("duration", 0) <= 0:
        raise ValueError("scenes and positive duration required")
    seen = set()
    last = -1
    for i, s in enumerate(config["scenes"]):
        if not re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]*", s.get("id", "")) or s["id"] in seen:
            raise ValueError(f"scenes[{i}].id: use a unique stable slug")
        seen.add(s["id"])
        if not last < s["start"] < config["duration"] or (not i and s["start"] != 0):
            raise ValueError(f"scenes[{i}].start: expected increasing times from zero")
        last = s["start"]
        if (
            not s.get("title")
            or s.get("component", "card") not in COMPONENTS[config.get("components", VERSION)]
        ):
            raise ValueError(
                f"scenes[{i}]: {name} requires a title and compatible component version"
            )
    style = {**PACKS[name], **config.get("brand", {}), **config.get("overrides", {})}
    for key in ("background", "ink", "accent"):
        if not re.fullmatch("#[a-fA-F0-9]{6}", style[key]):
            raise ValueError(f"{key}: use #RRGGBB")
    return style


def generate(source, config):
    base = source.parent
    config = dict(config)
    if config.get("profile"):
        config["brand"] = load(local(base, config["profile"]))
    style = {**config.get("brand", {}), **config.get("overrides", {})}
    for key in ("font", "insets", "gain", "platform", "captionSize"):
        if key in style:
            config[key] = style[key]
    events = config.get("events", [])
    words = load(local(base, config["words"])) if config.get("words") else []
    if config.get("timing"):
        timing = load(local(base, config["timing"]))
        words, events, config["voice"] = timing["words"], timing["events"], timing["voice"]
    aligned = align(words, events)
    if aligned["unresolved"]:
        raise ValueError(encode(aligned["unresolved"]))
    cues = {e["id"]: e["at"] for e in aligned["events"]}
    scenes = [
        {**s, "start": cues[s["cue"]] if s.get("cue") else s["start"]} for s in config["scenes"]
    ]
    config["scenes"] = scenes
    style = validate(config, base)
    w, h = FORMATS[config.get("format", "portrait")]
    top, right, bottom, left = margins(config)
    duration = float(config["duration"])
    font = local(base, config["font"])
    fontname = "assets/font" + font.suffix.lower()
    voice = local(base, config["voice"])
    with wave.open(str(voice), "rb") as f:
        seconds = f.getnframes() / f.getframerate()
    if seconds > duration + 0.05:
        raise ValueError("duration: voice exceeds timeline")
    result = {
        "assets/voice.wav": voice.read_bytes(),
        fontname: font.read_bytes(),
        "assets/gsap.min.js": local(base, config["gsap"]).read_bytes(),
        "components.json": encode(
            {"reel": config.get("components", VERSION), "style": config.get("style", "cards")}
        ),
    }
    ink, bg = style["ink"], style["background"]
    size = min(w, h)
    gain = float(config.get("gain", 1))
    if not 0 <= gain <= 1:
        raise ValueError("gain: choose 0 to 1")
    clips = [
        f'<audio id="voice" class="clip" data-start="0" data-track-index="2" data-duration="{seconds}" data-volume="{gain}" src="assets/voice.wav"></audio>'
    ]
    starts = {s["id"]: s["start"] for s in scenes}
    for i, s in enumerate(scenes):
        sid = "scene-" + s["id"]
        end = scenes[i + 1]["start"] if i + 1 < len(scenes) else duration
        length = round(end - s["start"], 6)
        title = escape(s["title"], quote=True)
        clips.append(
            f'<div id="host-{sid}" class="clip" data-timeline-label="{title}" data-composition-id="{sid}" data-composition-src="compositions/{sid}.html" data-start="{s["start"]}" data-duration="{length}" data-track-index="1" data-track-kind="graphics" data-width="{w}" data-height="{h}"></div>'
        )
        delay = cues[s["reveal"]] - s["start"] if "reveal" in s else 0
        if not 0 <= delay < length:
            raise ValueError(f"{sid}: reveal must be inside scene")
        result[f"compositions/{sid}.html"] = card(
            s, i, len(scenes), style, (w, h), (top, right, bottom, left), delay, length
        )
    captions = []
    if config.get("captions"):
        captions = srt(local(base, config["captions"]).read_text(encoding="utf-8-sig"))
    if config.get("wordCaptions"):
        captions = words
    for i, c in enumerate(captions):
        if not 0 <= c["start"] < c["end"] <= duration + 0.01:
            raise ValueError(f"captions[{i}] outside timeline")
        clips.append(
            f'<div id="caption-{i}" class="clip caption" data-track-index="3" data-track-kind="caption" data-start="{c["start"]}" data-duration="{round(c["end"] - c["start"], 6)}">{escape(c["text"])}</div>'
        )
    for i, sound in enumerate(config.get("effects", [])):
        src = local(base, sound["file"])
        impact = (
            cues[sound["cue"]]
            if "cue" in sound
            else starts[sound["scene"]] + sound.get("offset", 0)
        )
        timing = effect(src, impact, sound.get("gain", 1), sound.get("transient"))
        result[f"assets/fx{i}.wav"] = src.read_bytes()
        clips.append(
            f'<audio id="fx-{i}" class="clip" data-track-index="{4 + i}" data-start="{timing["start"]}" data-duration="{timing["duration"]}" data-media-start="{timing["trim"]}" data-volume="{timing["gain"]}" src="assets/fx{i}.wav"></audio>'
        )
    if captions:
        result["captions.srt"] = subtitles(captions)

    result["speech.json"] = encode(
        pronounce("\n".join(s.get("body", "") for s in scenes), config.get("pronunciation", {}))
    )
    result["index.html"] = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><script src="assets/gsap.min.js"></script>
<style>
@font-face{{font-family:Episode;src:url("{fontname}");font-weight:100 900}}
*{{box-sizing:border-box;margin:0}}
html,body{{width:{w}px;height:{h}px;overflow:hidden;background:{bg}}}
.clip{{position:absolute;inset:0}}
.caption{{inset:auto {right * 100}% {bottom * 100}% {left * 100}%;text-align:center;background:{ink};color:{bg};padding:8px;font:600 {int(config.get("captionSize", size * 0.035))}px Episode;z-index:5}}
</style></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{duration}" data-width="{w}" data-height="{h}" data-fps="30">
{chr(10).join(clips)}
</div>
<script>window.__timelines=window.__timelines||{{}};window.__timelines.main=gsap.timeline({{paused:true}});</script>
</body></html>
"""
    # Retain just the inputs needed to rebuild a linked take. No machine paths.
    blueprint = {
        key: config[key]
        for key in (
            "scenes",
            "components",
            "duration",
            "format",
            "style",
            "platform",
            "wordCaptions",
            "captionSize",
            "gain",
            "insets",
        )
        if key in config
    }
    blueprint.update(
        {
            "font": fontname,
            "gsap": "assets/gsap.min.js",
            "voice": "assets/voice.wav",
            "timing": "timing.json",
            "brand": {k: v for k, v in style.items() if k in PACKS["cards"]},
        }
    )
    if captions and not config.get("wordCaptions"):
        blueprint["captions"] = "captions.srt"
    blueprint["effects"] = [
        {**fx, "file": f"assets/fx{i}.wav"} for i, fx in enumerate(config.get("effects", []))
    ]
    result["timing.json"] = encode(
        {
            "events": aligned["events"],
            "voice": "assets/voice.wav",
            "words": words,
            "blueprint": blueprint,
        }
    )
    return result


def build(source, out, render=False, only=None):
    config = episode(source)
    variants = config.get("variants") or {"default": {}}
    if only and only not in variants:
        raise ValueError("Unknown variant")
    report = {}
    for key, overrides in variants.items():
        if only and key != only:
            continue
        if not re.fullmatch(r"[\w-]+", key):
            raise ValueError("Use a plain variant name")
        try:
            spec = {**config, **overrides}
            files = generate(source, spec)
            fingerprint = hashlib.sha256(spec.get("quality", "standard").encode())
            for name, body in sorted(files.items()):
                fingerprint.update(
                    name.encode()
                    + b"\0"
                    + hashlib.sha256(body if isinstance(body, bytes) else body.encode()).digest()
                )
            revision = fingerprint.hexdigest()
            project = local(out, key)
            target = out / f"{key}.mp4"
            cache = local(out, ".reel-local/" + key + ".json")
            state = load(cache, {})
            if project.exists():
                if state.get("revision") != revision or any(
                    not local(project, k).is_file() or digest(project / k) != v
                    for k, v in state.get("files", {}).items()
                ):
                    raise ValueError(
                        "Changed inputs or manual edits. Build to a fresh directory and review with refresh."
                    )
            else:
                project.mkdir(parents=True)
                for name, body in files.items():
                    save(local(project, name), body)
                migrate(project)
                state = {"revision": revision, "files": {k: digest(project / k) for k in files}}
                save(cache, state)
            inspect_project(project, True)
            if render:
                if (project / "reel.lock.json").exists():
                    from .project import lock

                    lock(project)
                if target.exists():
                    if digest(target) != state.get("export"):
                        raise ValueError("Untracked or modified export. Choose a new directory.")
                    report[key] = "cached"
                    continue
                with tempfile.TemporaryDirectory(dir=out) as t:
                    temp = Path(t) / target.name
                    subprocess.run(
                        [
                            "node",
                            CLI,
                            "render",
                            project,
                            "-o",
                            temp.resolve(),
                            "--quality",
                            spec.get("quality", "standard"),
                            "--fps",
                            "30",
                            "--workers",
                            "2",
                            "--no-browser-gpu",
                        ],
                        check=True,
                    )
                    info = probe(temp)
                    if (
                        (info["video"]["width"], info["video"]["height"])
                        != FORMATS[spec.get("format", "portrait")]
                        or "audio" not in info
                        or abs(float(info["video"]["duration"]) - spec["duration"]) > 0.05
                    ):
                        raise ValueError("Unexpected dimensions, duration or missing audio")
                    temp.rename(target)
                    save(cache, {**state, "export": digest(target)})
            report[key] = "rendered" if render else "built"
        except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
            report[key] = {"error": str(exc)}
    return report
