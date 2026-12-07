"""Verify the Career Intel showcase page and staged Career Intel Lite demo."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
LITE_DIR = SITE / "demos" / "career-intel-lite"


class CareerIntelShowcaseTest(unittest.TestCase):
    def test_showcase_page_links_demo_and_follows_site_conventions(self):
        page = SITE / "career-intel.html"
        self.assertTrue(page.is_file(), "career-intel.html must exist")
        html = page.read_text(encoding="utf-8")
        self.assertIn('href="demos/career-intel-lite/index.html"', html)
        self.assertEqual(html.count('href="/manifest.webmanifest"'), 1)
        self.assertIn('rel="apple-touch-icon" href="/assets/icons/apple-touch-icon.png"', html)
        self.assertIn("Informational aid only", html)
        self.assertIn("How it was built with AI", html)

        # Homepage links to both the showcase page and the live Lite demo.
        index_html = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="career-intel.html"', index_html)
        self.assertIn('href="demos/career-intel-lite/index.html"', index_html)

    def test_staged_lite_demo_assets_have_zero_external_loads_and_valid_json(self):
        required = (
            "index.html",
            "styles.css",
            "matcher.js",
            "app.js",
            "demo-index.json",
            "demo-companies.json",
            "lite_bundle_manifest.json",
        )
        for name in required:
            self.assertTrue((LITE_DIR / name).is_file(), f"Missing staged asset: {name}")

        external_re = re.compile(
            r"""(?:src|href)\s*=\s*["']https?://|fetch\s*\(\s*["']https?://|@import\s+url\s*\(\s*["']?https?://""",
            re.IGNORECASE,
        )
        for name in ("index.html", "styles.css", "matcher.js", "app.js"):
            text = (LITE_DIR / name).read_text(encoding="utf-8")
            self.assertIsNone(external_re.search(text), f"External resource load found in {name}")
            self.assertNotIn("innerHTML", text, f"Unsafe innerHTML found in {name}")

        lite_html = (LITE_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="../../career-intel.html"', lite_html)

        demo_index = json.loads((LITE_DIR / "demo-index.json").read_text(encoding="utf-8"))
        demo_companies = json.loads((LITE_DIR / "demo-companies.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(demo_index["posting_count"], 8)
        self.assertGreaterEqual(demo_companies["company_count"], 30)


if __name__ == "__main__":
    unittest.main()
