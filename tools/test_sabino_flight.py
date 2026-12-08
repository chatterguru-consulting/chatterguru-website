"""Automated integrity, privacy, provenance, and syntax tests for Sabino Canyon 3D Flight Studio."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from verify_s3_studio import HOUSE_LABEL, PRIVATE_TEXT

SITE = Path(__file__).resolve().parents[1]
URL_RE = re.compile(r"https?://[^\"'\s<>)]+")
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SabinoFlightStudioTest(unittest.TestCase):
    def test_files_privacy_zero_external_urls_and_manifest_digest(self):
        demo_dir = SITE / "demos/s3/fly-sabino"
        index = demo_dir / "index.html"
        js = demo_dir / "sabino-flight.js"
        css = demo_dir / "sabino-flight.css"
        terrain = demo_dir / "sabino-terrain.json"
        manifest_path = demo_dir / "manifest.json"

        for p in (index, js, css, terrain, manifest_path):
            self.assertTrue(p.is_file(), f"Missing {p.name}")
            txt = p.read_text(encoding="utf-8")
            self.assertEqual(PRIVATE_TEXT.findall(txt), [], f"Private text leaked in {p.name}")
            self.assertEqual(HOUSE_LABEL.findall(txt), [], f"House label leaked in {p.name}")
            self.assertEqual(URL_RE.findall(txt), [], f"External URL found in {p.name} (must be 100% self-hosted)")

        html = index.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"serviceWorker\s*\.\s*register\s*\(", html))
        self.assertIn("../vendor/cesium-1.119.0/Cesium.js", html)
        self.assertIn('id="sel-camera"', html)
        self.assertIn('id="sel-surface"', html)
        self.assertIn('id="pfdCanvas"', html)
        self.assertIn("not calibrated radiometry", html)

        # Verify JS syntax with Node
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required to syntax-check sabino-flight.js")
        proc = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"node --check failed: {proc.stderr}")

        # Verify manifest digest matches sabino-terrain.json exactly
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertRegex(manifest["source_commit"], FULL_SHA_RE)
        self.assertTrue(manifest["source_tree_clean"])
        self.assertFalse(manifest["osm_geometry_included"])
        self.assertRegex(manifest["audit_digest"], SHA256_RE)
        self.assertRegex(manifest["payload_sha256"], SHA256_RE)
        self.assertEqual(manifest["payload_sha256"], hashlib.sha256(terrain.read_bytes()).hexdigest())
        self.assertAlmostEqual(manifest["five_gps_obs_marks_rmse_m"], 0.3554, places=3)
        self.assertAlmostEqual(manifest["all_six_marks_rmse_m"], 3.5057, places=3)

        # Verify terrain JSON structure & guided route terrain clearance
        data = json.loads(terrain.read_text(encoding="utf-8"))
        self.assertEqual(data["grid"]["nx"], 161)
        self.assertEqual(data["grid"]["ny"], 161)
        self.assertGreaterEqual(len(data["guided_route"]), 100)
        for sample in data["guided_route"]:
            self.assertGreaterEqual(sample["z"] - sample["g"], 180.0, "Guided route must maintain >= 180 m AGL")

    def test_linked_from_workbench_and_studio(self):
        wb_js = (SITE / "assets/s3-workbench.js").read_text(encoding="utf-8")
        studio_html = (SITE / "s3-studio.html").read_text(encoding="utf-8")
        self.assertIn("demos/s3/fly-sabino/index.html?embed=1", wb_js)
        self.assertIn('href="demos/s3/fly-sabino/index.html"', studio_html)


if __name__ == "__main__":
    unittest.main()
