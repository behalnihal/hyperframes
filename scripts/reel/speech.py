"""Speech preparation and aligned cue operations. Times are seconds."""

import difflib
import re
import wave

import numpy as np

from .project import compatible, encode, load, local, transaction


def tokens(s):
    return re.findall(r"[\w']+", s.casefold().replace("’", "'"))


def align(words, events):
    sequence = []
    owners = []
    last = 0
    for i, word in enumerate(words):
        if not 0 <= word["start"] <= word["end"] or word["start"] < last:
            raise ValueError(f"words[{i}]: expected ordered start/end seconds")
        last = word["start"]
        for token in tokens(word["text"]):
            sequence.append(token)
            owners.append(i)
    resolved = []
    warnings = []
    for item in events:
        if item.get("pinned"):
            resolved.append(item)
            continue
        phrase = tokens(item["phrase"])
        hits = [
            i for i in range(len(sequence)) if phrase and sequence[i : i + len(phrase)] == phrase
        ]
        occurrence = item.get("occurrence", 1)
        if len(hits) > 1 and "occurrence" not in item:
            warnings.append({"id": item["id"], "reason": "ambiguous", "matches": len(hits)})
        elif not 1 <= occurrence <= len(hits):
            warnings.append({"id": item["id"], "reason": "missing", "matches": len(hits)})
        else:
            start = hits[occurrence - 1]
            i, j = owners[start], owners[start + len(phrase) - 1]
            at = words[i]["start"] + item.get("offset", 0)
            resolved.append(
                {
                    **item,
                    "span": [words[k].get("id", k) for k in (i, j)],
                    "at": round(max(0, at), 6),
                }
            )
    return {"events": resolved, "unresolved": warnings}


def replace_take(root, audio, words, apply=False):
    compatible(root)
    state = load(local(root, "timing.json"))
    if not state:
        raise ValueError("Expected timing.json with events and a voice path")
    result = align(words, state["events"])
    result["changes"] = [
        {"id": new["id"], "before": old.get("at"), "after": new["at"]}
        for new in result["events"]
        for old in state["events"]
        if old["id"] == new["id"] and old.get("at") != new["at"]
    ]
    if result["unresolved"]:
        return result
    with wave.open(str(audio), "rb") as f:
        length = f.getnframes() / f.getframerate()
        if words and words[-1]["end"] > length + 0.05:
            raise ValueError("Words exceed replacement audio length")
    if not state["voice"].endswith(".wav"):
        raise ValueError("Expected a WAV voice path")
    edits = {
        state["voice"]: audio.read_bytes(),
        "timing.json": encode({**state, "events": result["events"], "words": words}).encode(),
    }
    if state.get("blueprint"):
        edits = retime_project(root, state, edits, length)
        result["affectedFiles"] = sorted(
            k
            for k, v in edits.items()
            if not local(root, k).exists() or (root / k).read_bytes() != v
        )
    if apply:
        result["saved"] = transaction(root, edits, "replace take")
    return result


def pronounce(text, config):
    lookup = {**config.get("dictionary", {}), **config.get("overrides", {})}
    warnings = []
    if config.get("entry"):
        text = config["entry"]

    def say(match):
        term = match.group()
        value = lookup[term]
        if isinstance(value, str):
            return value
        provider = config.get("provider", "plain")
        if provider not in value:
            warnings.append(f"{term}: no pronunciation for {provider}")
            return term
        return value[provider]

    pattern = (
        r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(lookup, key=len, reverse=True))) + r")(?!\w)"
    )
    return {
        "script": text,
        "speech": re.sub(pattern, say, text) if lookup else text,
        "warnings": warnings,
    }


def srt(text):
    def clock(t):
        h, m, s = map(float, t.replace(",", ".").split(":"))
        return h * 3600 + m * 60 + s

    result = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.splitlines()
        a, b = lines[1].split(" --> ")
        result.append({"text": " ".join(lines[2:]), "start": clock(a), "end": clock(b)})
    return result


def subtitles(captions):
    def stamp(t):
        seconds, ms = divmod(round(t * 1000), 1000)
        minutes, s = divmod(seconds, 60)
        h, m = divmod(minutes, 60)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"

    return "".join(
        f"{i}\n{stamp(c['start'])} --> {stamp(c['end'])}\n{c['text']}\n\n"
        for i, c in enumerate(captions, 1)
    )


def check_captions(words, captions, config):
    aliases = config.get("aliases", {})

    def unpack(items):
        return [
            (token, i)
            for i, item in enumerate(items)
            for t in tokens(item["text"])
            for token in tokens(aliases.get(t, t))
        ]

    a, b = unpack(words), unpack(captions)
    issues = []

    def flag(kind, item, **values):
        issues.append(
            {
                "kind": kind,
                "time": item["start"],
                "end": item["end"],
                "text": item["text"],
                **values,
            }
        )

    for i, c in enumerate(captions):
        if i and captions[i - 1]["end"] > c["start"]:
            flag("overlap", c)
        length = c["end"] - c["start"]
        cps = len(c["text"]) / max(length, 0.001)
        if cps > config.get("maxCps", 22) or length < config.get("minDuration", 0.35):
            flag(
                "reading time",
                c,
                cps=round(cps, 2),
                limit=config.get("maxCps", 22),
                duration=round(length, 3),
                minimum=config.get("minDuration", 0.35),
            )
    matcher = difflib.SequenceMatcher(None, [t for t, _ in a], [t for t, _ in b], autojunk=False)
    for op, i, j, k, l in matcher.get_opcodes():
        if op != "equal":
            for t, idx in a[i:j]:
                flag("missing token", words[idx], token=t)
            for t, idx in b[k:l]:
                flag("unexpected token", captions[idx], token=t)
            continue
        for pos, offset in zip(range(i, j), range(k, l)):
            word, ci = words[a[pos][1]], b[offset][1]
            c = captions[ci]
            start = c["start"] - word["start"]
            end = c["end"] - word["end"]
            drift = max(start, -end, 0)
            if offset == 0 or b[offset - 1][1] != ci:
                drift = max(drift, abs(start))
            if offset == len(b) - 1 or b[offset + 1][1] != ci:
                drift = max(drift, abs(end))
            if drift > config.get("drift", 0.2):
                flag("caption drift", word, seconds=round(drift, 3), caption=ci + 1)
    return issues


def pauses(source, words, config, out=None):
    if config.get("origin") != "generated":
        raise ValueError("Pause editing is limited to explicitly generated takes")
    with wave.open(str(source), "rb") as f:
        params = f.getparams()
        raw = f.readframes(params.nframes)
    if params.sampwidth != 2:
        raise ValueError("Expected PCM 16-bit WAV")
    rate = params.framerate
    stride = params.nchannels * 2
    gaps = []
    chunks = []
    shifted = []
    cursor = delta = 0
    align(words, [])
    for i, word in enumerate(words):
        shifted.append(
            {**word, "start": word["start"] + delta / rate, "end": word["end"] + delta / rate}
        )
        if i + 1 == len(words):
            break
        category = config.get("after", {}).get(
            word.get("id", str(i)), "sentence" if re.search(r"[.?!]$", word["text"]) else None
        )
        if category not in config["gaps"]:
            continue
        start = round(word["end"] * rate)
        end = round(words[i + 1]["start"] * rate)
        size = round(config["gaps"][category] * rate)
        if not cursor <= start <= end <= params.nframes or size < 0:
            raise ValueError(f"Invalid gap at word {i}")
        if size < end - start:
            samples = np.frombuffer(raw[start * stride : end * stride], "<i2")
            if np.max(np.abs(samples.astype(float)), initial=0) > config.get("quietLimit", 250):
                raise ValueError(f"Gap {i} contains audible samples. Review alignment.")
        chunks.append(raw[cursor * stride : start * stride])
        chunks.append(
            raw[start * stride : min(start + size, end) * stride]
            + bytes(max(0, size - end + start) * stride)
        )
        cursor = end
        gaps.append(
            {
                "after": i,
                "category": category,
                "before": (end - start) / rate,
                "afterSeconds": size / rate,
            }
        )
        delta += size - end + start
    chunks.append(raw[cursor * stride :])
    if out:
        if out.exists():
            raise ValueError("Choose a fresh output. The raw take is retained.")
        with wave.open(str(out), "wb") as f:
            f.setparams(params)
            f.writeframes(b"".join(chunks))
    return {"changes": gaps, "words": shifted, **align(shifted, config.get("events", []))}


def effect(path, impact, gain=1, transient=None):
    if not path.is_file():
        raise ValueError(f"Missing sound effect: {path}")
    with wave.open(str(path), "rb") as f:
        if f.getsampwidth() != 2:
            raise ValueError("Expected PCM 16-bit WAV")
        samples = (
            np.frombuffer(f.readframes(f.getnframes()), "<i2")
            .astype(float)
            .reshape(-1, f.getnchannels())
        )
        rate = f.getframerate()
    peak = (
        round(transient * rate)
        if transient is not None
        else int(np.argmax(np.max(abs(samples), axis=1)))
    )
    if not 0 <= peak < len(samples) or not 0 <= gain <= 1 or impact < 0:
        raise ValueError("Check effect gain, impact and transient offset")
    start = round(impact * rate) - peak
    return {
        "start": max(0, start) / rate,
        "trim": max(0, -start) / rate,
        "gain": gain,
        "duration": (len(samples) + min(0, start)) / rate,
    }


def retime_project(root, state, edits, length):
    # Stage a complete rebuild. Refuse to overwrite manual changes to any affected file.
    import tempfile
    from pathlib import Path

    from .episode import generate
    from .project import inspect_project, save

    blueprint = state["blueprint"]
    previous = generate(root / "timing.json", blueprint)
    with wave.open(str(local(root, state["voice"])), "rb") as f:
        delta = length - f.getnframes() / f.getframerate()
    spec = {**blueprint, "duration": round(blueprint["duration"] + delta, 6)}
    with tempfile.TemporaryDirectory() as folder:
        stage = Path(folder)
        dependencies = [spec["gsap"], spec["font"], *[fx["file"] for fx in spec["effects"]]]
        if spec.get("captions"):
            if delta:
                raise ValueError(
                    "Retiming external SRT requires updated captions. Use wordCaptions for linked timing."
                )
            dependencies.append(spec["captions"])
        for name in dependencies:
            save(local(stage, name), local(root, name).read_bytes())
        for name, data in edits.items():
            save(local(stage, name), data)
        updated = generate(stage / "timing.json", spec)
        for name, data in updated.items():
            save(local(stage, name), data)
            if data == previous.get(name) or name == "speech.json":
                continue
            if name.endswith((".html", ".srt")) and local(root, name).read_text() != previous[name]:
                raise ValueError(f"{name}: preserve manual edits with refresh before retiming")
            edits[name] = data.encode() if isinstance(data, str) else data
        actual = inspect_project(stage, True)
        edits["reel.json"] = encode({**compatible(root), **actual}).encode()
    return edits
