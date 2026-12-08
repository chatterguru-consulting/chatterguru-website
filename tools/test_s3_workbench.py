"""Automated checks for WEB-01 Unified S³ Web Workbench Shell (s3-workbench.html)."""

from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

from verify_s3_studio import HOUSE_LABEL, PRIVATE_TEXT

SITE = Path(__file__).resolve().parents[1]
URL_RE = re.compile(r"https?://[^\"'\s<>)]+")


class S3WorkbenchShellTest(unittest.TestCase):
    def test_workbench_html_pwa_accessibility_and_privacy(self):
        page = SITE / "s3-workbench.html"
        css = SITE / "assets/s3-workbench.css"
        js = SITE / "assets/s3-workbench.js"
        for p in (page, css, js):
            self.assertTrue(p.is_file(), f"Missing {p.name}")
            txt = p.read_text(encoding="utf-8")
            self.assertEqual(PRIVATE_TEXT.findall(txt), [], f"Private text leaked in {p.name}")
            self.assertEqual(HOUSE_LABEL.findall(txt), [], f"House label leaked in {p.name}")

        html = page.read_text(encoding="utf-8")
        # PWA tags checked by test_site_app.py
        self.assertEqual(html.count('href="/manifest.webmanifest"'), 1)
        self.assertIn('rel="apple-touch-icon" href="/assets/icons/apple-touch-icon.png"', html)
        self.assertIn('content="Chatterguru"', html)
        # Zero unauthorized external URLs (only canonical self-origin)
        for u in URL_RE.findall(html):
            self.assertTrue(u.startswith("https://www.chatterguru.com/"), f"Unexpected external URL: {u}")

        # Unique IDs and all 4 ordered priority studios present
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)), "Duplicate id attributes in s3-workbench.html")
        for studio_id in ("st-flight", "st-anywhere", "st-comms", "st-satcom"):
            self.assertIn(f'id="{studio_id}"', html)
        self.assertIn('role="tablist"', html)
        self.assertIn('id="wb-offline-banner"', html)
        self.assertIn('id="wb-lane-select"', html)
        self.assertIn('id="wb-job-json"', html)

        # No unreachable private/remote lanes exposed as active options
        lane_block = re.search(r'<select id="wb-lane-select".*?</select>', html, re.S)
        self.assertIsNotNone(lane_block)
        opts = re.findall(r"<option[^>]*>", lane_block.group(0))
        self.assertEqual(len(opts), 1, "Only reachable L0 lane should appear in active selector")

    def test_workbench_js_syntax_and_preset_targets_exist(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required to syntax-check assets/s3-workbench.js")
        js_path = SITE / "assets/s3-workbench.js"
        proc = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"node --check failed: {proc.stderr}")

        js_text = js_path.read_text(encoding="utf-8")
        # Every local target referenced in src/standalone/guide/receiptUrl/href must exist on disk
        for rel in set(re.findall(r'"(demos/s3/[^"?#]+|s3-[a-z0-9-]+\.html)"', js_text)):
            self.assertTrue((SITE / rel).is_file(), f"Missing target referenced by s3-workbench.js: {rel}")

        # Public scope: no radar-performance or recorded-radar scenes in the Workbench navigation
        for scene in ("demos/s3/coverage/sabino-canyon/index.html", "demos/s3/coverage/south-mountain/index.html",
                      "demos/s3/studio/", "demos/s3/aesa/", "demos/s3/recorded-crossing/"):
            self.assertNotIn(scene, js_text, f"Workbench must not navigate to {scene} pending release review")
        self.assertNotRegex(js_text, r"\b(jam|jammer|jamming)\b")
        # Fetched receipts are never treated as markup
        self.assertNotIn("innerHTML", js_text)
        self.assertNotIn("insertAdjacentHTML", js_text)
        # The example request is labelled as illustrative, not as an executable contract
        html = (SITE / "s3-workbench.html").read_text(encoding="utf-8")
        self.assertIn("Illustrative only", html)
        self.assertNotIn("Offline-safe", html)
        self.assertNotRegex(html, r"(?i)verifiable")
        self.assertNotRegex(js_text, r"(?i)verifiable")
        # Tabs control a real tabpanel
        self.assertIn('id="wb-main" role="tabpanel"', html)

        # s3-studio.html links to s3-workbench.html
        studio_html = (SITE / "s3-studio.html").read_text(encoding="utf-8")
        self.assertIn('href="s3-workbench.html"', studio_html)


if __name__ == "__main__":
    unittest.main()
