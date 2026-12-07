"""Verify the Career Intel Workbench showcase page and real screenshot asset."""

from __future__ import annotations

import struct
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]


class CareerIntelShowcaseTest(unittest.TestCase):
    def test_showcase_page_follows_site_conventions_and_links_real_workbench_screenshot(self):
        page = SITE / "career-intel.html"
        self.assertTrue(page.is_file(), "career-intel.html must exist")
        html = page.read_text(encoding="utf-8")
        self.assertEqual(html.count('href="/manifest.webmanifest"'), 1)
        self.assertIn('rel="apple-touch-icon" href="/assets/icons/apple-touch-icon.png"', html)
        self.assertIn("Informational aid only", html)
        self.assertIn("How it was built with AI", html)
        self.assertIn('src="assets/career-intel/workbench-discover-companies.png"', html)
        self.assertNotIn("demos/career-intel-lite", html)

        # Homepage links cleanly to career-intel.html.
        index_html = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="career-intel.html"', index_html)
        self.assertNotIn("demos/career-intel-lite", index_html)

    def test_workbench_screenshot_is_valid_png_and_no_static_lite_folder_exists(self):
        img = SITE / "assets" / "career-intel" / "workbench-discover-companies.png"
        self.assertTrue(img.is_file(), "Missing Workbench screenshot asset")
        head = img.read_bytes()[:24]
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", head[16:24])
        self.assertGreaterEqual(width, 800)
        self.assertGreaterEqual(height, 400)
        self.assertFalse((SITE / "demos" / "career-intel-lite").exists())


if __name__ == "__main__":
    unittest.main()
