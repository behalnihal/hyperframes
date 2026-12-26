"""Portable sidecars and reversible refreshes for local HyperFrames projects."""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from importlib.metadata import version
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "packages/cli/bin/hyperframes.mjs"
IGNORE = """/.hyperframes/
/.thumbnails/
/.waveform-cache/
/.reel-local/
/renders/
/out/
.DS_Store
.env*
"""
MANIFEST = "reel.json"


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def encode(data):
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"


def load(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def local(root, name):
    if not name or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError(f"{name}: use a project-relative path")
    path = root
    for part in Path(name).parts:
        path /= part
        if path.is_symlink():
            raise ValueError(f"{name}: copy linked files into the project")
    return path


def save(path, data):
    if not isinstance(data, (str, bytes)):
        data = encode(data)
    if isinstance(data, str):
        data = data.encode()
    if path.exists() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def transaction(root, edits, operation):
    """Snapshot only changed paths. Roll back if any replacement fails."""
    edits = {
        k: v
        for k, v in edits.items()
        if not local(root, k).exists() or local(root, k).read_bytes() != v
    }
    if not edits:
        return []
    history = local(root, ".reel-local/history")
    history.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(dir=history))
    before = {}
    for i, name in enumerate(sorted(edits)):
        file = local(root, name)
        before[name] = str(i) if file.exists() else None
        if file.exists():
            shutil.copy2(file, backup / str(i))
    try:
        for name, body in edits.items():
            save(local(root, name), body)
        save(
            backup / "undo.json",
            {
                "operation": operation,
                "before": before,
                "after": {k: digest(root / k) for k in edits},
            },
        )
    except Exception:
        restore(root, backup, before)
        raise
    return sorted(edits)


def restore(root, folder, before):
    for name, key in before.items():
        path = local(root, name)
        if key is None:
            path.unlink(missing_ok=True)
        else:
            save(path, local(folder, key).read_bytes())


def undo(root):
    records = sorted(
        local(root, ".reel-local/history").glob("*/undo.json"), key=lambda p: p.stat().st_mtime_ns
    )
    if not records:
        raise ValueError("No recorded change")
    last = records[-1]
    record = load(last)
    for key, checksum in record["after"].items():
        if digest(local(root, key)) != checksum:
            raise ValueError(f"{key} changed after {record['operation']}. Save your edits first.")
    restore(root, last.parent, record["before"])
    last.rename(last.with_suffix(".restored"))
    return record["operation"]


class Source(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.references = set()
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a))
        for key in ("src", "data-composition-src", "poster"):
            if key in a:
                self.references.add(a[key])
        if tag == "link" and a.get("rel") in ("stylesheet", "preload"):
            self.references.add(a.get("href"))
        self.css(a.get("style") or "")

    def handle_data(self, text):
        if self.lasttag == "style":
            self.css(text)

    def css(self, text):
        self.references.update(re.findall(r"""url\(\s*['"]?([^'")\s]+)""", text))


def inspect_project(root, require_voice=False):
    files, scenes, voices = {}, [], []
    todo = [("index.html", "project")]
    duration = None
    while todo:
        name, parent = todo.pop()
        if name in files:
            continue
        path = local(root, name)
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"{parent} → {name}: restore the missing or empty asset")
        files[name] = digest(path)
        if path.suffix.lower() not in (".html", ".css"):
            continue
        text = path.read_text()
        doc = Source(text if path.suffix == ".html" else f"<style>{text}</style>")
        for ref in sorted(doc.references, key=str):
            if ref and ref.startswith(("data:", "#")):
                continue
            url = urlsplit(ref or "")
            if not ref or url.scheme or url.netloc or ref.startswith("/"):
                raise ValueError(f"{name} → {ref}: bundle a local relative asset")
            target = unquote(url.path)
            if path.suffix == ".css":
                target = os.path.normpath(str(Path(name).parent / target))
            todo.append((target, name))
        for tag, a in doc.tags:
            if (
                tag == "audio"
                and a.get("src")
                and (
                    a.get("id") in ("voice", "narration") or a.get("data-audio-role") == "narration"
                )
            ):
                voices.append(a["src"])
            if name != "index.html" or "data-composition-id" not in a:
                continue
            if duration is None:
                duration = float(a["data-duration"])
            if "data-composition-src" in a:
                scenes.append(
                    {
                        "id": a.get("id") or a["data-composition-id"],
                        "label": a.get("data-timeline-label", a["data-composition-id"]),
                        "start": float(a.get("data-start", 0)),
                        "duration": float(a["data-duration"]),
                        "source": a["data-composition-src"],
                    }
                )
    if not duration or duration <= 0:
        raise ValueError("index.html: set a positive root data-duration")
    if require_voice and not voices:
        raise ValueError('index.html: add narration with id="voice" or data-audio-role="narration"')
    if len({s["id"] for s in scenes}) != len(scenes):
        raise ValueError("Assign unique stable IDs to scene hosts")
    return {
        "version": 1,
        "duration": duration,
        "scenes": sorted(scenes, key=lambda s: (s["start"], s["id"]))
        or [
            {
                "id": "main",
                "source": "index.html",
                "start": 0,
                "duration": duration,
                "label": "Main",
            }
        ],
        "voices": sorted(voices),
        "assets": {k: v for k, v in files.items() if not k.endswith(".html")},
    }


def compatible(root):
    current = load(local(root, MANIFEST), {})
    if current.get("version", 0) not in (0, 1):
        raise ValueError("Unknown project version. Read-only. Upgrade the tool before writing.")
    return current


def migrate(root):
    current = compatible(root)
    manifest = {**current, **inspect_project(root)}
    manifest.setdefault("overrides", {})
    ignore = local(root, ".gitignore")
    prior = ignore.read_text() if ignore.exists() else ""
    lines = [s for s in IGNORE.splitlines() if s not in prior.splitlines()]
    new = (
        prior
        + ("\n" if prior and not prior.endswith("\n") else "")
        + "".join(x + "\n" for x in lines)
    )
    return transaction(
        root, {MANIFEST: encode(manifest).encode(), ".gitignore": new.encode()}, "migrate"
    )


def renderer_digest():
    directory = ROOT / "packages/cli"
    files = [CLI, *sorted((directory / "dist").rglob("*.js"))]
    if len(files) == 1:
        raise ValueError("Build the HyperFrames CLI before locking a renderer")
    hashes = {str(path.relative_to(directory)): digest(path) for path in files}
    return hashlib.sha256(encode(hashes).encode()).hexdigest()


def environment(root):
    project = inspect_project(root)
    browser = os.environ.get("HYPERFRAMES_BROWSER_PATH")
    if not browser:
        raise ValueError("Set HYPERFRAMES_BROWSER_PATH to the browser used for capture")
    return {
        "cli": load(ROOT / "packages/cli/package.json")["version"],
        "renderer": renderer_digest(),
        "node": run("node", "--version"),
        "platform": [platform.system(), platform.machine()],
        "python": platform.python_version(),
        "packages": {name: version(name) for name in ("numpy", "Pillow")},
        "dependencies": digest(ROOT / "bun.lock"),
        "installedDependencies": digest(ROOT / "node_modules/.package-lock.json")
        if (ROOT / "node_modules/.package-lock.json").is_file()
        else None,
        "browser": run(browser, "--version"),
        "ffmpeg": run("ffmpeg", "-version").splitlines()[0],
        "components": load(local(root, "components.json"), {}),
        "resources": {
            k: v
            for k, v in project["assets"].items()
            if k.endswith((".js", ".woff", ".woff2", ".otf", ".ttf"))
        },
    }


def lock(root, upgrade=False):
    compatible(root)
    current = environment(root)
    path = local(root, "reel.lock.json")
    old = load(path)
    if path.exists() and not upgrade:
        if not isinstance(old, dict) or not old:
            raise ValueError("Invalid renderer lock. Restore it or review before --upgrade")
        if old == current:
            return []
        raise ValueError(
            "Environment drift. Review before --upgrade:\n"
            + encode(
                {
                    k: {"locked": old.get(k), "actual": current.get(k)}
                    for k in old.keys() | current.keys()
                    if old.get(k) != current.get(k)
                }
            )
        )
    return transaction(root, {"reel.lock.json": encode(current).encode()}, "lock")


def merge_hosts(before, incoming, user):
    """Apply host attribute changes by stable ID without disturbing Studio's data-hf-id."""
    tag = re.compile(r'<[a-z][\w-]*(?:\s+[\w:-]+="[^"]*")*\s*>')
    attrs = re.compile(r' ([\w:-]+)="([^"]*)"')

    def index(text):
        result = {}
        for match in tag.finditer(text):
            fields = dict(attrs.findall(match.group()))
            key = fields.get("id")
            if key in result:
                return {}
            if key:
                result[key] = (fields, match)
        return result

    previous, next_tags, manual = map(index, (before, incoming, user))
    if not previous or previous.keys() != next_tags.keys():
        return None

    # Leaf text changes must keep the attributes that Studio adds on first edit.
    def leaf(text, opening):
        name = opening.group()[1:].split()[0].rstrip(">")
        value = re.compile(r"([^<]*)</" + re.escape(name) + r">").match(text, opening.end())
        return value

    changes = []
    for key, (_, match) in previous.items():
        if key not in manual:
            return None
        original = leaf(before, match)
        next_value = leaf(incoming, next_tags[key][1])
        if original and next_value and original.group() != next_value.group():
            live_value = leaf(user, manual[key][1])
            if not live_value or live_value.group() not in (original.group(), next_value.group()):
                return None
            changes.append((original, next_value.group(), live_value, next_value.group()))
    for key, (old, match) in previous.items():
        fields, updated = next_tags[key]
        if match.group() == updated.group():
            continue
        if key not in manual or fields.keys() != old.keys():
            return None
        live, target = manual[key]
        for name, value in fields.items():
            if value != old[name] and live.get(name) not in (old[name], value):
                return None

        def replace(attr, fields=fields, old=old):
            name = attr[1]
            if fields.get(name) != old.get(name):
                return f' {name}="{fields[name]}"'
            return attr[0]

        changes.append((match, updated.group(), target, attrs.sub(replace, target.group())))
    candidate = before
    for match, replacement, target, edited in sorted(changes, key=lambda row: -row[0].start()):
        candidate = candidate[: match.start()] + replacement + candidate[match.end() :]
    if candidate != incoming:
        return None
    for _, _, target, edited in sorted(changes, key=lambda item: -item[2].start()):
        user = user[: target.start()] + edited + user[target.end() :]
    return user


def refresh(root, base, new, resolution=None):
    """Three-way merge from immutable last generated and fresh project directories."""
    compatible(root)
    edits, conflicts, overrides = {}, {}, {}
    for file in sorted(base.rglob("*.html")):
        key = file.relative_to(base).as_posix()
        if any(p.startswith(".") for p in Path(key).parts):
            continue
        original, generated, current = [local(p, key) for p in (base, new, root)]
        if not all(f.is_file() for f in (generated, current)):
            raise ValueError(f"{key}: scene deletion requires manual review")
        before, incoming, user = [f.read_text() for f in (original, generated, current)]
        merged = user
        if incoming != before and user != incoming:
            if user == before:
                merged = incoming
            elif (hosts := merge_hosts(before, incoming, user)) is not None:
                merged = hosts
            else:
                proc = subprocess.run(
                    [
                        "git",
                        "merge-file",
                        "-p",
                        "--diff3",
                        "-L",
                        "Studio",
                        "-L",
                        "base",
                        "-L",
                        "generator",
                        current,
                        original,
                        generated,
                    ],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if proc.returncode == 0:
                    merged = proc.stdout
                elif not 0 < proc.returncode < 128:
                    raise ValueError(proc.stderr)
                else:
                    conflicts[key] = proc.stdout
                    if resolution:
                        merged = local(resolution, key).read_text()
                        if re.search(
                            r"^(<<<<<<<|=======|>>>>>>>|\|\|\|\|\|\|\|)", merged, re.MULTILINE
                        ):
                            raise ValueError(f"Unresolved conflict in {key}")
        if merged != incoming:
            import difflib

            overrides[key] = list(
                difflib.unified_diff(
                    incoming.splitlines(True),
                    merged.splitlines(True),
                    fromfile="generator",
                    tofile="Studio",
                    n=0,
                )
            )
        edits[key] = merged.encode()
    for path in new.rglob("*.html"):
        name = path.relative_to(new).as_posix()
        if name in edits or any(p.startswith(".") for p in Path(name).parts):
            continue
        if local(root, name).exists():
            raise ValueError(f"{name} already exists")
        edits[name] = local(new, name).read_bytes()
    if conflicts and not resolution:
        folder = local(root, ".reel-local/conflicts")
        folder.mkdir(parents=True, exist_ok=True)
        report = Path(tempfile.mkdtemp(dir=folder))
        for key, diff in conflicts.items():
            save(local(report, key), diff)
        raise ValueError(f"Resolve marked files in {report} and retry with --resolution {report}")
    edits["reel.overrides.json"] = encode(overrides).encode()
    return transaction(root, edits, "refresh")
