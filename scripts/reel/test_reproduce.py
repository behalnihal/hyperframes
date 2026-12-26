from unittest.mock import patch

from .project import load, lock, save
from .reproduce import reproduce
from .test_delivery import Sandbox
from .test_workflow import audio


class Reproduction(Sandbox):
    def setUp(self):
        super().setUp()
        audio(self.root / "voice.wav", [0] * 1000)
        save(self.root / "font.woff2", b"wOF2fixture")
        save(self.root / "gsap.js", "// fixture")
        self.spec = self.root / "spec.json"
        save(
            self.spec,
            {
                "font": "font.woff2",
                "gsap": "gsap.js",
                "voice": "voice.wav",
                "duration": 1,
                "scenes": [{"id": "intro", "start": 0, "title": "Test"}],
            },
        )
        self.environment = self.enterContext(
            patch(__package__ + ".project.environment", return_value={"cli": "1"})
        )
        self.render = self.enterContext(patch(__package__ + ".episode.subprocess.run"))
        self.reference = self.root / "original/reproduction.json"

    def baseline(self):
        def render(command, **kwargs):
            save(command[command.index("-o") + 1], b"mp4")

        self.render.side_effect = render
        info = {"video": {"width": 1080, "height": 1920, "duration": "1"}, "audio": {}}
        self.enterContext(patch(__package__ + ".episode.probe", return_value=info))
        self.streams = self.enterContext(
            patch(__package__ + ".reproduce.decoded", return_value={"video": "a", "audio": "b"})
        )
        _, failed = reproduce(self.spec, self.reference.parent)
        self.assertFalse(failed)
        self.render.reset_mock()

    def test_empty_lock_blocks_capture(self):
        save(self.root / "reel.lock.json", {})
        with self.assertRaisesRegex(ValueError, "Invalid renderer lock"):
            lock(self.root)

    def test_no_render_on_drift(self):
        self.baseline()
        self.environment.return_value = {"cli": "2"}
        with self.assertRaisesRegex(ValueError, "Environment drift"):
            reproduce(self.spec, self.root / "drift", self.reference)
        save(self.root / "gsap.js", "// changed")
        with self.assertRaisesRegex(ValueError, "inputs differ"):
            reproduce(self.spec, self.root / "changed", self.reference)
        self.render.assert_not_called()

    def test_compare_and_keep_failed_output(self):
        self.baseline()
        report, failed = reproduce(self.spec, self.root / "same", self.reference)
        self.assertFalse(failed)
        self.assertEqual(report["changedStreams"], [])
        self.streams.return_value = {"video": "a", "audio": "other"}
        out = self.root / "different"
        report, failed = reproduce(self.spec, out, self.reference)
        self.assertTrue(failed)
        self.assertEqual(report["changedStreams"], ["audio"])
        self.assertEqual(load(out / "reproduction.json")["decoded"]["audio"], "other")
        with self.assertRaisesRegex(ValueError, "new output"):
            reproduce(self.spec, out, self.reference)
