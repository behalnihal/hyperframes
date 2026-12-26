from .components.film import Film
from .project import inspect_project, load, save
from .test_delivery import Sandbox


class Films(Sandbox):
    def film(self, root, version="1.0.0", cut="fade"):
        save(root / "assets/audio/transcript.json", [{"text": "Cache", "start": 1, "end": 2}])
        save(root / "assets/audio/voice.wav", b"test")
        save(root / "assets/gsap.min.js", b"test")
        film = Film(root, "#fff", version=version, cut=cut)
        first = film.scene("intro", 0)
        film.txt(first, "label", 500, "Cache", 40, "#222")
        film.fin("#label", 0)
        film.scene("diagram", film.T(0, "cache"))
        film.svg("diagram", "art", "<circle/>")
        return film

    def test_independent_versions_and_repeatable_exports(self):
        old = self.film(self.root)
        old.write("")
        source = self.root / "compositions/film.html"
        archived = source.read_bytes()
        new = self.root / "new"
        self.film(new, "1.1.0", "drop").write("")
        self.assertIn("y:260", (new / "compositions/film.html").read_text())
        self.assertEqual(load(new / "components.json")["reel"], "1.1.0")
        old.write("")
        self.assertEqual(archived, source.read_bytes())
        self.assertNotIn(b"y:260", archived)
        self.assertEqual(load(self.root / "components.json")["reel"], "1.0.0")
        self.assertIn("assets/gsap.min.js", inspect_project(self.root, True)["assets"])

    def test_reject_unsupported_versions_and_missing_inputs(self):
        for version, cut in (("1.0.0", "drop"), ("2.0.0", "fade")):
            with self.assertRaisesRegex(ValueError, "transition"):
                self.film(self.root, version, cut)
        film = self.film(self.root)
        with self.assertRaisesRegex(ValueError, "word 0"):
            film.T(0, "miss")
        with self.assertRaisesRegex(ValueError, "composition ID"):
            film.write("", "../outside")
        (self.root / "assets/gsap.min.js").unlink()
        with self.assertRaisesRegex(ValueError, "gsap"):
            film.write("")
        self.assertEqual(self.page.read_text(), self.html)
