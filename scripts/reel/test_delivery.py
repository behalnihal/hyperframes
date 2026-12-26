import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from PIL import Image

from .delivery import metadata, package, qa
from .media import FF, audio, baseline, compare, master, picture, probe
from .project import digest, inspect_project, load, lock, migrate, refresh, save, undo


class Sandbox(unittest.TestCase):
    def setUp(self):
        ctx = tempfile.TemporaryDirectory()
        self.addCleanup(ctx.cleanup)
        self.root = Path(ctx.name)
        self.page = self.root / "index.html"
        self.html = '<div data-composition-id="main" data-duration="3">\n<div id="a" style="left:0">Label</div>\n</div>'
        save(self.page, self.html)


class Projects(Sandbox):
    def test_migrate(self):
        self.assertTrue(migrate(self.root))
        self.assertFalse(migrate(self.root))
        self.assertEqual(self.page.read_text(), self.html)
        self.assertEqual(undo(self.root), "migrate")
        self.assertFalse((self.root / "reel.json").exists())
        save(self.root / "reel.json", {"version": 99})
        with self.assertRaisesRegex(ValueError, "Read-only"):
            migrate(self.root)
        self.assertEqual(load(self.root / "reel.json"), {"version": 99})

    def test_files(self):
        for src in ("missing.woff2", "../outside", "https://example.org/a"):
            save(self.page, self.html + f'<style>@font-face{{src:url("{src}")}}</style>')
            with self.assertRaises(ValueError):
                inspect_project(self.root)
        save(self.page, self.html)
        with self.assertRaisesRegex(ValueError, "voice"):
            inspect_project(self.root, True)
        (self.root / "alias").symlink_to(self.page)
        save(self.page, self.html + '<img src="alias">')
        with self.assertRaisesRegex(ValueError, "linked"):
            inspect_project(self.root)

    def test_version_drift(self):
        with patch(
            __package__ + ".project.environment",
            side_effect=[{"cli": "1"}, {"cli": "2"}, {"cli": "2"}],
        ):
            lock(self.root)
            with self.assertRaisesRegex(ValueError, "drift"):
                lock(self.root)
            lock(self.root, True)
            undo(self.root)
            self.assertEqual(load(self.root / "reel.lock.json"), {"cli": "1"})

    def test_merge(self):
        a, b, c = [self.root / n for n in ("generated", "new", "current")]
        for p in (a, b, c):
            save(p / "index.html", self.html)
            save(p / "caption.html", "Title")
        edited = self.html.replace('id="a"', 'data-hf-id="abc" id="a"').replace(
            "left:0", "left:5px"
        )
        save(c / "index.html", edited)
        save(b / "caption.html", "Subtitle")
        refresh(c, a, b)
        self.assertEqual((c / "index.html").read_text(), edited)
        self.assertEqual((c / "caption.html").read_text(), "Subtitle")
        undo(c)
        save(b / "index.html", self.html.replace("left:0", "left:9px"))
        with self.assertRaisesRegex(ValueError, "Resolve"):
            refresh(c, a, b)
        self.assertEqual((c / "caption.html").read_text(), "Title")
        marker = next(c.glob(".reel-local/conflicts/*/index.html"))
        self.assertIn("<<<<<<< Studio", marker.read_text())
        save(marker, self.html)
        refresh(c, a, b, marker.parent)
        undo(c)
        self.assertEqual((c / "index.html").read_text(), edited)

    def test_studio_leaf_merge(self):
        from .project import merge_hosts

        source = '<h1 id="a">GraphQL</h1><p id="b">Fields</p>'
        manual = '<h1 id="a" style="translate:70px 100px">GraphQL</h1><p data-hf-id="hf-b" id="b">Fields</p>'
        edit = source.replace("Fields", "Exact fields")
        self.assertEqual(
            merge_hosts(source, edit, manual), manual.replace("Fields", "Exact fields")
        )
        self.assertIsNone(merge_hosts(source, edit, manual.replace("Fields", "Other")))

    def test_chapters(self):
        for i in ("a", "b"):
            save(self.root / (i + ".html"), "<template></template>")
        page = self.html + "".join(
            f'<div id="{n}" data-composition-id="{n}" data-composition-src="{n}.html" data-start="{i}" data-duration=".5"></div>'
            for i, n in enumerate("ab")
        )
        save(self.page, page)
        path = self.root / "publish.json"
        draft = metadata(self.root, path, {"script": "Example"})
        draft["chapters"][0]["title"] = "My copy"
        save(path, draft)
        save(self.page, page.replace('start="0"', 'start="2"'))
        updated = metadata(self.root, path, {})
        self.assertEqual(updated["chapters"][1], {"id": "a", "title": "My copy", "start": 2})
        with self.assertRaises(ValueError):
            metadata(self.root, path, {"limits": {"title": 2}})

    def test_archive(self):
        file = self.root / "subtitles.srt"
        save(file, "subtitle")
        save(self.root / ".env", "private")
        plan = {"revision": "r1", "files": {file.name: digest(file)}}
        archive = self.root / "release.zip"
        package(self.root, plan, archive)
        with ZipFile(archive) as z:
            self.assertEqual(z.namelist(), ["manifest.json", file.name])
            self.assertIn(b"r1", z.read("manifest.json"))
        save(file, "changed")
        with self.assertRaisesRegex(ValueError, "stale"):
            package(self.root, plan, self.root / "b.zip")


class Delivery(Sandbox):
    def setUp(self):
        super().setUp()
        self.video = self.root / "test.mp4"
        frames = np.full((60, 64, 64), 96, dtype=np.uint8)
        frames[3:6] = 0
        frames[10] = 255
        frames[20:40, :, 16:40] = 235
        frames[40:, :, 40:64] = 235
        subprocess.run(
            [
                *FF,
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "-s",
                "64x64",
                "-r",
                "20",
                "-i",
                "-",
                "-f",
                "lavfi",
                "-i",
                "sine=f=500:d=1",
                "-af",
                "apad=pad_dur=1",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                self.video,
            ],
            input=frames.tobytes(),
            check=True,
        )

    def test_anomalies(self):
        _, issues, _ = picture(self.video, 20, {"freezeSeconds": 0.7})
        flags = [row[:3] for row in issues]
        self.assertIn(("blank", 3, 5), flags)
        self.assertIn(("flash", 10, 10), flags)
        self.assertIn(("freeze", 21, 39), flags)
        self.assertIn(("jump", 40, 40), flags)
        out = self.root / "review"
        r = qa(self.video, out, {"audio": False})
        self.assertTrue(all((out / p).exists() for i in r["issues"] for p in i["images"]))
        second = qa(
            self.video,
            out,
            {"audio": False, "black": [[0.15, 0.3]], "holds": [[1, 3]], "cuts": [1, 2]},
        )
        self.assertTrue(any(x.startswith("blank") for x in second["fixed"]))
        self.assertTrue(any(x["status"] == "outstanding" for x in second["issues"]))
        self.assertFalse(any(x["first"] == 40 for x in second["issues"]))

    def test_audio(self):
        streams = probe(self.video)

        def flags(s, config):
            return [row[0] for row in audio(self.video, s, 3, 20, config)[1]]

        self.assertIn("missing narration", flags({}, {}))
        self.assertEqual(
            set(flags(streams, {"truePeak": -25, "silenceSeconds": 0.7})),
            {"silence", "audio drift", "peak"},
        )
        self.assertEqual(flags(streams, {"silence": [[0.95, 2]]}), ["audio drift"])
        self.assertNotIn("mix mismatch", flags(streams, {"referenceMix": str(self.video)}))
        expected = self.root / "expected.wav"
        subprocess.run([*FF, "-f", "lavfi", "-i", "sine=f=500:d=2", expected], check=True)
        self.assertIn("mix mismatch", flags(streams, {"referenceMix": str(expected)}))
        result = master(self.video, self.root / "result.mp4", {"lufs": -18})
        self.assertAlmostEqual(result["after"]["input_i"], -18, delta=0.5)

    def test_references(self):
        from PIL import ImageDraw

        a, b = [self.root / n for n in ("a.png", "b.png")]
        img = Image.new("RGB", (140, 70), "gray")
        img.save(a)
        img.save(b)
        dest = self.root / "approved"

        def check(approve=False):
            return baseline(dest, [a, b], ["hook:0", "example:2"], {}, approve)

        v1 = check(True)
        ImageDraw.Draw(img).text((5, 5), "Edited", fill="black")
        img.save(b)
        result = check()
        self.assertEqual(result["hook:0"]["status"], "pass")
        self.assertEqual(result["example:2"]["status"], "changed")
        self.assertTrue((dest / result["example:2"]["diff"]).exists())
        self.assertEqual(check(True)["previous"], v1["approved"])
        self.assertTrue((dest / v1["approved"] / "reference.json").exists())
        self.assertEqual(
            compare(img, img.point(lambda p: p + 3), self.root / "noise")["fraction"], 0
        )
