"""Regression tests for staging reviewed Learn media."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from stage_learning_release import EXTENSIONS, SCHEMA, stage_release


def _example_lesson(folder: Path, lesson_id: str, title: str, voice: str) -> dict:
    folder.mkdir()
    files = {}
    for role, extension in EXTENSIONS.items():
        name = f"{lesson_id}.{extension}"
        payload = f"{lesson_id} fixture {role}\n".encode()
        (folder / name).write_bytes(payload)
        files[role] = {"name": name, "bytes": len(payload), "sha256": sha256(payload).hexdigest()}
    entry = {
        "id": lesson_id,
        "title": title,
        "summary": "Plot a point, then compare it to <another> point.",
        "roadmap": "Geometry",
        "duration_s": 39.7,
        "transcript": ["Compare point A & point B."],
        "files": files,
    }
    catalog = {"schema": SCHEMA, "voice": voice, "lessons": [entry]}
    (folder / "lessons.json").write_text(json.dumps(catalog), encoding="utf-8")
    return catalog


class StageLearningReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        self.page = self.site / "s3-learn.html"
        self.page.write_text(
            '<main><p>The narration uses a synthetic voice.</p>\n'
            '<article class="learn-video" id="lesson-average">old average card</article>\n'
            '<article class="learn-video" id="lesson-triangle">old triangle card</article>\n'
            '<article class="learn-video" id="lesson-line">old line card</article>\n'
            '<ul><li><p><strong>Read now.</strong> Points and angles.</p>'
            '<p><strong>Watch now.</strong> <a href="#lesson-average">averages</a> and '
            '<a href="#lesson-line">lines</a>.</p></li>'
            '<li><p><strong>Watch now.</strong> <a href="#lesson-line">lines</a>.</p></li></ul>'
            '<p>Continue to <a href="#lesson-line">lines</a>.</p></main>\n',
            encoding="utf-8",
        )
        self.first = self.root / "first"
        self.second = self.root / "second"
        self.catalog = _example_lesson(self.first, "average", "Average <two> points", "AI voice & consent")
        _example_lesson(self.second, "triangle", "Compare triangles", "Invited narrator")
        self.out = self.root / "overlay"

    def test_stages_exact_selection_in_html_order_and_escapes_text(self) -> None:
        (self.first / "unselected-sample.wav").write_bytes(b"private fixture")
        result = stage_release(self.site, [self.second, self.first], self.out)
        self.assertEqual(result, self.out)
        media = self.out / "assets" / "learn"
        manifest = json.loads((media / "lessons.json").read_text(encoding="utf-8"))
        self.assertEqual([lesson["id"] for lesson in manifest["lessons"]], ["average", "triangle"])
        self.assertEqual(manifest["lessons"][0]["voice"], "AI voice & consent")
        self.assertEqual(manifest["lessons"][1]["voice"], "Invited narrator")
        expected_names = {
            f"{lesson_id}.{extension}"
            for lesson_id in ("average", "triangle")
            for extension in EXTENSIONS.values()
        }
        self.assertEqual({file.name for file in media.iterdir()}, expected_names | {"lessons.json"})
        rendered = (result / "s3-learn.html").read_text(encoding="utf-8")
        self.assertIn("Average &lt;two&gt; points", rendered)
        self.assertIn("Compare point A &amp; point B.", rendered)
        self.assertIn("AI voice &amp; consent", rendered)
        self.assertIn("Geometry · 0:40", rendered)
        self.assertIn("Each lesson lists its narration credit.", rendered)
        self.assertIn("<strong>Read now.</strong> Points and angles.", rendered)
        self.assertEqual(rendered.count("<strong>Watch now.</strong>"), 1)
        self.assertLess(rendered.index('id="lesson-average"'), rendered.index('id="lesson-triangle"'))
        self.assertNotIn("lesson-line", rendered)
        for role in EXTENSIONS:
            asset = manifest["lessons"][0]["files"][role]
            self.assertIn(f"{asset['name']}?v={asset['sha256'][:16]}", rendered)
            self.assertEqual((media / asset["name"]).read_bytes(), (self.first / asset["name"]).read_bytes())
        self.assertIn("old line card", self.page.read_text(encoding="utf-8"))

    def test_rejects_mismatched_hash_and_leaves_no_output(self) -> None:
        asset = self.first / "average.vtt"
        asset.write_bytes(b"x" * asset.stat().st_size)
        with self.assertRaisesRegex(ValueError, "content hash mismatch"):
            stage_release(self.site, [self.first], self.out)
        self.assertFalse(self.out.exists())

    def test_rejects_path_escape_in_manifest(self) -> None:
        self.catalog["lessons"][0]["files"]["audio"]["name"] = "../voice-recording.m4a"
        (self.first / "lessons.json").write_text(json.dumps(self.catalog), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "expected asset"):
            stage_release(self.site, [self.first], self.out)
        self.assertFalse(self.out.exists())

    def test_rejects_multiple_lessons_in_one_source_directory(self) -> None:
        self.catalog["lessons"].append(self.catalog["lessons"][0])
        (self.first / "lessons.json").write_text(json.dumps(self.catalog), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "exactly one lesson"):
            stage_release(self.site, [self.first], self.out)
        self.assertFalse(self.out.exists())

    def test_rejects_duplicate_input_or_missing_card(self) -> None:
        with self.assertRaisesRegex(ValueError, "Duplicate lesson"):
            stage_release(self.site, [self.first, self.first], self.out)
        self.page.write_text("<main></main>", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "No Learn card"):
            stage_release(self.site, [self.first], self.out)
        self.assertFalse(self.out.exists())

    def test_rejects_existing_output_directory(self) -> None:
        self.out.mkdir()
        saved = self.out / "existing.txt"
        saved.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "must be new"):
            stage_release(self.site, [self.first], self.out)
        self.assertEqual(saved.read_text(encoding="utf-8"), "keep")

    def test_appends_new_lesson_only_when_requested(self) -> None:
        new = self.root / "new"
        _example_lesson(new, "noise", "Measure noise", "AI voice")
        with self.assertRaisesRegex(ValueError, "No Learn card for noise"):
            stage_release(self.site, [new, self.first], self.out)

        stage_release(self.site, [new, self.first], self.out, append_new=True)
        manifest = json.loads((self.out / "assets/learn/lessons.json").read_text(encoding="utf-8"))
        self.assertEqual([lesson["id"] for lesson in manifest["lessons"]], ["average", "noise"])
        rendered = (self.out / "s3-learn.html").read_text(encoding="utf-8")
        self.assertLess(rendered.index('id="lesson-average"'), rendered.index('id="lesson-noise"'))
        self.assertNotIn("old line card", rendered)


if __name__ == "__main__":
    unittest.main()
