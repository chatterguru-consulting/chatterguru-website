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


def served_name(rel):
    """Package path on the website: GitHub Pages drops names starting with "_", so __init__.py is init.py."""
    return re.sub(r"__init__\.py$", "init.py", rel)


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

        # Only reachable public lanes (L0 static + L1 Pyodide opt-in) appear in active selector
        lane_block = re.search(r'<select id="wb-lane-select".*?</select>', html, re.S)
        self.assertIsNotNone(lane_block)
        opts = re.findall(r"<option[^>]*>", lane_block.group(0))
        self.assertEqual(len(opts), 2, "Only reachable L0 and opt-in L1 lanes should appear in active selector")
        # The private L3 job API is never offered to visitors (WEB-04: loopback/tailnet only, no CORS).
        self.assertNotIn('wb-workstation-connect', html)
        self.assertNotIn('ts.net', html)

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

    def test_web02_pyodide_comms_lab_integrity_and_opt_in_safety(self):
        import hashlib
        import json

        py_dir = SITE / "demos/s3/comms-pyodide"
        index = py_dir / "index.html"
        worker = py_dir / "worker.js"
        manifest_path = py_dir / "pkg/package_manifest.json"
        for p in (index, worker, manifest_path):
            self.assertTrue(p.is_file(), f"Missing WEB-02 file: {p}")
            txt = p.read_text(encoding="utf-8")
            self.assertEqual(PRIVATE_TEXT.findall(txt), [], f"Private text leaked in {p.name}")
            self.assertEqual(HOUSE_LABEL.findall(txt), [], f"House label leaked in {p.name}")

        # Zero external URLs in index.html (Pyodide CDN URL lives ONLY inside opt-in worker.js)
        html = index.read_text(encoding="utf-8")
        self.assertEqual(URL_RE.findall(html), [], "WEB-02 index.html must make zero external URL references")
        self.assertIsNone(re.search(r"serviceWorker\s*\.\s*register\s*\(", html))

        # worker.js passes node --check and uses pinned jsDelivr Pyodide URL only
        node = shutil.which("node")
        self.assertIsNotNone(node)
        proc = subprocess.run([node, "--check", str(worker)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"worker.js syntax error: {proc.stderr}")
        worker_txt = worker.read_text(encoding="utf-8")
        self.assertIn("https://cdn.jsdelivr.net/pyodide/v0.27.5/full/", worker_txt)
        self.assertIn("verify_mounted_files", worker_txt)

        # Verify every packaged Python file matches package_manifest.json SHA-256
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["profile"], "civilian_comms")
        self.assertTrue(manifest["source_tree_clean"])
        self.assertEqual(len(manifest["source_commit"]), 40)
        for rel, exp_sha in manifest["file_sha256"].items():
            if not rel.startswith("src/"):
                continue
            actual_file = py_dir / "pkg" / served_name(rel[4:])
            self.assertTrue(actual_file.is_file(), f"Missing packaged Python file: {actual_file}")
            self.assertEqual(hashlib.sha256(actual_file.read_bytes()).hexdigest(), exp_sha)


    def test_no_lab_depends_on_a_file_the_host_will_not_publish(self):
        for lab in sorted((SITE / "demos/s3").glob("*-pyodide")):
            hidden = [p.relative_to(SITE).as_posix() for p in lab.rglob("*")
                      if p.name.startswith(("_", ".")) and "__pycache__" not in p.parts]
            self.assertEqual(hidden, [], "GitHub Pages (Jekyll) will answer 404 for these")


if __name__ == "__main__":
    unittest.main()
