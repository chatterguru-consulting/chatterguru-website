"""Automated integrity, privacy, and wiring checks for 1v1 Arcade Dogfight & homepage surfacing."""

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


class ArcadeDogfightAndHomeNavTest(unittest.TestCase):
    def test_arcade_dogfight_assets_privacy_syntax_and_manifest(self):
        demo_dir = SITE / "demos/s3/arcade-dogfight"
        files = ("index.html", "arcade-dogfight.css", "arcade-dogfight.js", "manifest.json")
        for name in files:
            p = demo_dir / name
            self.assertTrue(p.is_file(), f"Missing {p}")
            txt = p.read_text(encoding="utf-8")
            self.assertEqual(PRIVATE_TEXT.findall(txt), [], f"Private text leaked in {name}")
            self.assertEqual(HOUSE_LABEL.findall(txt), [], f"House label leaked in {name}")
            self.assertEqual(URL_RE.findall(txt), [], f"Unexpected external URL in {name}")

        html = (demo_dir / "index.html").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"serviceWorker\s*\.\s*register\s*\(", html))

        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js required to syntax-check arcade-dogfight.js")
        for js_file in (demo_dir / "arcade-dogfight.js", SITE / "assets/s3-gamepad.js"):
            proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"node --check failed on {js_file.name}: {proc.stderr}")
        gp_txt = (SITE / "assets/s3-gamepad.js").read_text(encoding="utf-8")
        self.assertEqual(PRIVATE_TEXT.findall(gp_txt), [])
        self.assertEqual(HOUSE_LABEL.findall(gp_txt), [])
        self.assertEqual(URL_RE.findall(gp_txt), [])
        wb_html = (SITE / "s3-workbench.html").read_text(encoding="utf-8")
        self.assertIn('allow="gamepad"', wb_html)

        manifest = json.loads((demo_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "s3-arcade-dogfight-manifest-v2")
        self.assertEqual(manifest["external_hosts"], [])
        self.assertEqual(len(manifest["source_commit"]), 40)
        self.assertTrue(manifest["source_tree_clean"])
        # Explicit inventory must include all first-party runtime dependencies including shared s3-gamepad.js
        inv = manifest["file_sha256"]
        required_deps = {
            "demos/s3/arcade-dogfight/index.html",
            "demos/s3/arcade-dogfight/arcade-dogfight.css",
            "demos/s3/arcade-dogfight/arcade-dogfight.js",
            "assets/s3-gamepad.js",
        }
        self.assertTrue(required_deps.issubset(inv.keys()), f"Missing runtime deps in manifest: {required_deps - set(inv)}")
        for rel_path, expected_sha in inv.items():
            f = SITE / rel_path
            self.assertTrue(f.is_file(), f"Manifest entry missing on disk: {rel_path}")
            self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(), expected_sha, f"Hash mismatch for {rel_path}")
        canonical_blob = json.dumps(inv, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self.assertEqual(manifest["payload_sha256"], hashlib.sha256(canonical_blob).hexdigest())
        self.assertFalse(manifest["hardware_verification"]["physical_dualshock4_verified"])

    def test_homepage_studio_and_workbench_surface_new_demos(self):
        home = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="s3-workbench.html"', home)
        self.assertIn('href="demos/s3/arcade-dogfight/index.html"', home)
        self.assertIn('href="demos/s3/fly-sabino/index.html"', home)
        self.assertIn('href="demos/s3/comms-pyodide/index.html"', home)
        self.assertEqual([m for m in PRIVATE_TEXT.findall(home) if m != "chatterpaul@chatterguru.com"], [])
        self.assertEqual(HOUSE_LABEL.findall(home), [])

        studio = (SITE / "s3-studio.html").read_text(encoding="utf-8")
        self.assertIn('href="s3-workbench.html"', studio)
        self.assertIn('href="demos/s3/arcade-dogfight/index.html"', studio)
        self.assertIn('href="demos/s3/comms-pyodide/index.html"', studio)

        wb_js = (SITE / "assets/s3-workbench.js").read_text(encoding="utf-8")
        self.assertIn('"arcade-dogfight"', wb_js)
        self.assertIn('"demos/s3/arcade-dogfight/index.html?embed=1"', wb_js)


if __name__ == "__main__":
    unittest.main()
