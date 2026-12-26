import wave

import numpy as np
from PIL import Image

from . import speech, visual
from .episode import build, generate, validate
from .project import digest, load, save, undo
from .test_delivery import Sandbox


def audio(file, samples):
    with wave.open(str(file), "wb") as f:
        f.setparams((1, 2, 1000, 0, "NONE", "not compressed"))
        f.writeframes(np.array(samples, dtype="<i2").tobytes())


class Voice(Sandbox):
    def setUp(self):
        super().setUp()
        self.words = [
            {"id": "a", "text": "API", "start": 0, "end": 0.2},
            {"id": "b", "text": "API", "start": 0.5, "end": 0.7},
        ]
        self.events = [
            {"id": "show", "phrase": "API", "occurrence": 2, "offset": -0.15},
            {"id": "manual", "pinned": True, "at": 0.2},
        ]
        self.file = self.root / "voice.wav"
        audio(self.file, [1000] * 200 + [0] * 300 + [2000] * 200)

    def test_anchors(self):
        r = speech.align(self.words, self.events)
        self.assertEqual(r["events"][0]["at"], 0.35)
        bad = speech.align(self.words, [{"id": "1", "phrase": "API"}, {"id": "2", "phrase": "foo"}])
        self.assertEqual([w["reason"] for w in bad["unresolved"]], ["ambiguous", "missing"])

    def test_audio_undo(self):
        next_take = self.root / "next.wav"
        audio(next_take, [333] * 1000)
        old = digest(self.file)
        timing = {
            "voice": "voice.wav",
            "words": self.words,
            "events": speech.align(self.words, self.events)["events"],
        }
        save(self.root / "timing.json", timing)
        words = [self.words[0], {**self.words[1], "start": 0.7, "end": 1}]
        preview = speech.replace_take(self.root, next_take, words)
        self.assertEqual(digest(self.file), old)
        self.assertEqual(preview["changes"], [{"id": "show", "before": 0.35, "after": 0.55}])
        result = speech.replace_take(self.root, next_take, words, True)
        self.assertEqual(result["events"][1]["at"], 0.2)
        self.assertEqual(digest(self.file), digest(next_take))
        undo(self.root)
        self.assertEqual(digest(self.file), old)
        self.assertEqual(load(self.root / "timing.json"), timing)

    def test_gaps(self):
        out = self.root / "spaced.wav"
        cfg = {"gaps": {"number": 0.4}, "after": {"a": "number"}, "events": self.events}
        with self.assertRaises(ValueError):
            speech.pauses(self.file, self.words, cfg, out)
        result = speech.pauses(self.file, self.words, {**cfg, "origin": "generated"}, out)
        self.assertEqual(result["events"][0]["at"], 0.45)
        with wave.open(str(out)) as f:
            self.assertEqual(
                np.frombuffer(f.readframes(800), "<i2").tolist(),
                [1000] * 200 + [0] * 400 + [2000] * 200,
            )

    def test_caption_drift(self):
        caps = [{"text": "api", "start": 0.3, "end": 0.5}]
        issues = speech.check_captions(self.words, caps, {})
        self.assertIn(("caption drift", 0), [(i["kind"], i["time"]) for i in issues])
        self.assertIn(("missing token", 0.5), [(i["kind"], i["time"]) for i in issues])
        cfg = {"aliases": {"api": "interface"}, "minDuration": 0.1, "maxCps": 60}
        self.assertEqual(
            speech.check_captions(
                self.words, [{**w, "text": "Interface"} for w in self.words], cfg
            ),
            [],
        )

    def test_pronunciation(self):
        cfg = {
            "dictionary": {"API": "A P I", "DB": {"other": "database"}},
            "overrides": {"API": "ay pee eye"},
        }
        result = speech.pronounce("API DB", cfg)
        self.assertEqual(result["speech"], "ay pee eye DB")
        self.assertEqual(result["script"], "API DB")
        self.assertTrue(result["warnings"])
        self.assertEqual(
            speech.pronounce("API DB", {**cfg, "entry": "API"})["speech"], "ay pee eye"
        )
        self.assertIn("API", speech.subtitles(self.words))

    def test_effect(self):
        click = self.root / "click.wav"
        with self.assertRaisesRegex(ValueError, "Missing"):
            speech.effect(click, 0)
        audio(click, [0] * 120 + [22000] + [0] * 50)
        for at in (0, 0.03, 0.8, 1.3):
            fx = speech.effect(click, at)
            self.assertAlmostEqual(fx["start"] + 0.12 - fx["trim"], at)
            self.assertGreaterEqual(fx["start"], 0)


class Frames(Sandbox):
    def test_motion(self):
        def box(name, x):
            return {"kind": "text", "label": name, "selector": name, "box": [x, 0.3, x + 0.1, 0.4]}

        frames = [
            {
                "width": 1080,
                "height": 1920,
                "time": i / 30,
                "elements": [box("a", 0.3), box("b", x)],
            }
            for i, x in enumerate([0.1, 0.26, 0.31, 0.6])
        ]
        rows = visual.layout(frames, 30, {})
        self.assertEqual([r[:3] for r in rows], [["collision", 1, 2]])
        self.assertEqual(visual.layout(frames, 30, {"allowOverlap": [["a", "b"]]}), [])

    def test_profiles_and_contrast(self):
        label = {
            "kind": "text",
            "label": "Title",
            "selector": "edge",
            "box": [0.72, 0.3, 0.83, 0.31],
        }
        row = {"width": 1080, "height": 1920, "elements": [label], "time": 0}
        path = self.root / "flat.png"
        Image.new("RGB", (1080, 1920), "gray").save(path)
        row["path"] = path
        self.assertEqual(
            {r[0] for r in visual.layout([row], 30, {"platform": "Shorts"})},
            {"small text", "low contrast"},
        )
        self.assertIn("unsafe", [r[0] for r in visual.layout([row], 30, {"platform": "TikTok"})])

    def test_formats(self):
        src = self.root / "config.json"
        audio(self.root / "v.wav", [0] * 1000)
        save(self.root / "font.woff2", b"wOF2fixture")
        save(self.root / "gsap.js", "// fixture")
        cfg = {
            "font": "font.woff2",
            "gsap": "gsap.js",
            "voice": "v.wav",
            "duration": 1,
            "scenes": [{"id": "intro", "start": 0, "title": "Small test"}],
            "variants": {"one": {"format": "portrait"}, "two": {"format": "invalid"}},
        }
        save(src, cfg)
        first = build(src, self.root / "projects")
        self.assertEqual(first["one"], "built")
        self.assertIn("error", first["two"])
        page = self.root / "projects/one/index.html"
        before = page.stat().st_mtime_ns
        cfg["variants"]["two"]["format"] = "square"
        save(src, cfg)
        self.assertEqual(build(src, self.root / "projects", only="two"), {"two": "built"})
        self.assertEqual(build(src, self.root / "projects")["one"], "built")
        self.assertEqual(page.stat().st_mtime_ns, before)
        with self.assertRaisesRegex(ValueError, "font"):
            validate({**cfg, "font": "absent.woff"}, self.root)
        with self.assertRaisesRegex(ValueError, "component"):
            validate({**cfg, "scenes": [{**cfg["scenes"][0], "component": "absent"}]}, self.root)
        cfg.update({"profile": "brand.json", "overrides": {"ink": "#000000"}})
        for ink in ("#aaaabb", "#ccddee"):
            save(self.root / "brand.json", {"ink": ink, "accent": ink})
            html = generate(src, cfg)["compositions/scene-intro.html"]
            self.assertIn("#000000", html)
            self.assertIn(ink, html)

    def test_linked_project_replacement(self):
        cfg = {
            "scenes": [
                {"id": "intro", "title": "A", "start": 0},
                {"id": "next", "title": "B", "cue": "swap"},
            ],
            "duration": 1,
            "wordCaptions": True,
            "words": "words.json",
            "font": "demo.woff2",
            "gsap": "gsap.js",
            "voice": "speech.wav",
            "events": [{"id": "swap", "phrase": "two"}],
        }
        src = self.root / "spec.json"
        save(src, cfg)
        save(self.root / "demo.woff2", "wOF2sample")
        save(self.root / "gsap.js", "// local")
        save(self.root / "words.json", [{"text": "two", "start": 0.4, "end": 0.6}])
        audio(self.root / "speech.wav", [10] * 900)
        audio(self.root / "long.wav", [20] * 1100)
        out = self.root / "build"
        self.assertEqual(build(src, out), {"default": "built"})
        project = out / "default"
        page = project / "index.html"
        before = digest(page)
        args = (project, self.root / "long.wav", [{"text": "two", "start": 0.6, "end": 0.8}])
        result = speech.replace_take(*args)
        self.assertEqual(digest(page), before)
        self.assertIn("captions.srt", result["affectedFiles"])
        speech.replace_take(*args, apply=True)
        self.assertIn('data-start="0.6"', page.read_text())
        undo(project)
        self.assertEqual(digest(page), before)
        save(page, page.read_text() + "<!-- edit -->")
        with self.assertRaisesRegex(ValueError, "manual edits"):
            speech.replace_take(*args, apply=True)

    def test_independent_component_upgrade(self):
        src = self.root / "spec.json"
        audio(self.root / "v.wav", [0] * 900)
        save(self.root / "font.woff2", b"wOF2fixture")
        save(self.root / "gsap.js", "// fixture")
        cfg = {
            "font": "font.woff2",
            "gsap": "gsap.js",
            "voice": "v.wav",
            "duration": 1,
            "components": "1.0.0",
            "scenes": [{"id": "demo", "start": 0, "title": "Client"}],
        }
        old = generate(src, cfg)
        new = {
            **cfg,
            "scenes": [
                {**cfg["scenes"][0], "component": "flow", "nodes": ["Client", "Cache", "API"]}
            ],
        }
        with self.assertRaisesRegex(ValueError, "component"):
            generate(src, new)
        diagram = generate(src, {**new, "components": "1.1.0"})
        self.assertIn("<svg", diagram["compositions/scene-demo.html"])
        self.assertEqual(old, generate(src, cfg))
