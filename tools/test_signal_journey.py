"""Checks for the Signal Journey lesson (demos/s3/signal-journey): opt-in download, listed and hashed files, no private text."""

import hashlib
import json
from pathlib import Path
import re
import sys
import unittest

SITE = Path(__file__).resolve().parents[1]
PAGE = SITE / "demos/s3/signal-journey"
sys.path.insert(0, str(SITE / "tools"))
from test_s3_workbench import HOUSE_LABEL, PRIVATE_TEXT, URL_RE, served_name  # noqa: E402


class SignalJourney(unittest.TestCase):
    def test_nothing_external_before_opt_in(self):
        for name in ("index.html", "lab.js"):
            self.assertEqual(URL_RE.findall((PAGE / name).read_text(encoding="utf-8")), [], name)

    def test_every_published_file_is_listed_hashed_and_free_of_private_text(self):
        manifest = json.loads((PAGE / "pkg/package_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["profile"], "civilian_signal_journey")
        self.assertTrue(manifest["source_tree_clean"])
        listed = {served_name(rel): sha for rel, sha in manifest["file_sha256"].items() if rel.startswith("src/")}
        served = {p.relative_to(PAGE / "pkg").as_posix() for p in (PAGE / "pkg/src").rglob("*") if p.is_file()}
        self.assertEqual(served, set(listed))
        for rel, sha in listed.items():
            self.assertEqual(hashlib.sha256((PAGE / "pkg" / rel).read_bytes()).hexdigest(), sha, rel)
        for path in (p for p in PAGE.rglob("*") if p.is_file()):
            text = path.read_text(encoding="utf-8")
            self.assertEqual(PRIVATE_TEXT.findall(text), [], path.name)
            self.assertEqual(HOUSE_LABEL.findall(text), [], path.name)
            self.assertNotIn("ts" + ".net", text, path.name)
            self.assertFalse(path.name.startswith(("_", ".")), "GitHub Pages does not publish " + path.name)

    def test_visitors_and_search_engines_can_find_it(self):
        html = (PAGE / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("noindex", html)
        self.assertIsNotNone(re.search(r'href="/s3-studio.html"', html))
        self.assertIn('href="demos/s3/signal-journey/index.html"', (SITE / "s3-studio.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
