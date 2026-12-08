"""Automated verification for the Sabino Canyon 3D coverage and RF Comms & SATCOM demos."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse

from verify_s3_studio import HOUSE_LABEL, PRIVATE_TEXT

SITE = Path(__file__).resolve().parents[1]

URL_RE = re.compile(r"https?://[^\"'\s<>)]+")
SCRIPT_RE = re.compile(r"<script(?:\s+[^>]*)?>(.*?)</script>", re.S)


def _check_inline_scripts_with_node(html: str, label: str) -> None:
    node = shutil.which("node")
    if not node:
        return
    for idx, body in enumerate(SCRIPT_RE.findall(html)):
        stripped = body.strip()
        if not stripped or stripped.startswith("{"):
            continue
        with tempfile.NamedTemporaryFile(
            "w", suffix=f"_{label}_{idx}.js", encoding="utf-8", delete=False
        ) as tf:
            tf.write(stripped)
            tmp_path = Path(tf.name)
        try:
            proc = subprocess.run([node, "--check", str(tmp_path)], capture_output=True, text=True)
            if proc.returncode != 0:
                raise AssertionError(f"node --check failed for {label} script[{idx}]: {proc.stderr}")
        finally:
            tmp_path.unlink(missing_ok=True)


class NewS3DemosTest(unittest.TestCase):
    def test_sabino_canyon_coverage_demo_safety_and_integrity(self):
        page = SITE / "demos/s3/coverage/sabino-canyon/index.html"
        self.assertTrue(page.is_file(), "Sabino Canyon coverage page is missing")
        html = page.read_text(encoding="utf-8")

        self.assertEqual(PRIVATE_TEXT.findall(html), [], "Leaked local path or email in Sabino Canyon demo")
        self.assertEqual(HOUSE_LABEL.findall(html), [], "House-numbered address found in Sabino Canyon demo")
        self.assertIsNone(re.search(r"serviceWorker\s*\.\s*register\s*\(", html))

        self.assertIn("../../vendor/cesium-1.119.0/Cesium.js", html)
        self.assertIn("../../../../s3-studio.html", html)
        self.assertIn("../../../../s3-coverage-guide.html", html)
        self.assertIn("USGS", html)
        self.assertIn("OpenStreetMap", html)
        self.assertIn("ODbL", html)

        allowed_hosts = {"basemap.nationalmap.gov", "opendatacommons.org"}
        for raw in URL_RE.findall(html):
            host = urlparse(raw).hostname
            self.assertIn(host, allowed_hosts, f"Unexpected external host in Sabino Canyon demo: {raw}")

        _check_inline_scripts_with_node(html, "sabino")

    def test_comms_satcom_explorer_data_safety_and_provenance(self):
        page = SITE / "demos/s3/comms-satcom/index.html"
        self.assertTrue(page.is_file(), "Comms & SATCOM explorer page is missing")
        html = page.read_text(encoding="utf-8")

        self.assertEqual(PRIVATE_TEXT.findall(html), [], "Leaked local path or email in Comms/SATCOM demo")
        self.assertEqual(HOUSE_LABEL.findall(html), [], "House-numbered address found in Comms/SATCOM demo")
        self.assertEqual(URL_RE.findall(html), [], "Comms/SATCOM demo must be zero-CDN / zero external URLs")
        self.assertIsNone(re.search(r"serviceWorker\s*\.\s*register\s*\(", html))

        self.assertIn('href="../../../s3-studio.html"', html)
        self.assertIn('href="../../../s3-comms-satcom-guide.html"', html)

        m = re.search(r'<script id="comms-satcom-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m, "Missing embedded comms-satcom-data JSON")
        data = json.loads(m.group(1).replace("<\\/", "</"))

        prov = data["provenance"]
        self.assertEqual(prov["source_repo"], "chatterguru-radar-eccm-sandbox")
        self.assertTrue(len(prov["source_commit"]) >= 7)
        self.assertEqual(len(prov["payload_sha256_prefix"]), 16)
        self.assertGreaterEqual(len(prov["modules"]), 6)

        for key in ("leo_550", "leo_1200", "meo_8062", "geo_101w"):
            self.assertIn(key, data["orbits"])
        self.assertIn("arid_sw|ka_20|0.01", data["link_budget"]["sweeps"])
        self.assertIn("temperate_ma|ka_20|0.01", data["link_budget"]["sweeps"])
        self.assertIn("S.580|2.4|12", data["interference"]["asi"])
        self.assertIn("cw|3", data["interference"]["jammer"])
        self.assertIn("noise|3", data["interference"]["jammer"])
        self.assertIn("uma|3.5", data["tr38901"]["curves"])
        self.assertIn("TDL-C|300", data["tdl"]["cases"])

        # Sanity physics checks on exported Python values
        cw_rob = data["interference"]["jammer"]["cw|3"]["power_robbing_db"][-1]
        noise_rob = data["interference"]["jammer"]["noise|3"]["power_robbing_db"][-1]
        self.assertGreater(cw_rob, noise_rob, "CW jammer must cause deeper TWTA capture than noise jammer")

        def _assert_all_finite(obj):
            if isinstance(obj, float):
                self.assertTrue(math.isfinite(obj))
            elif isinstance(obj, list):
                for item in obj:
                    _assert_all_finite(item)
            elif isinstance(obj, dict):
                for val in obj.values():
                    _assert_all_finite(val)

        _assert_all_finite(data)
        _check_inline_scripts_with_node(html, "comms_satcom")

    def test_guide_and_studio_links_resolve(self):
        guide = SITE / "s3-comms-satcom-guide.html"
        studio = SITE / "s3-studio.html"
        self.assertTrue(guide.is_file())
        guide_html = guide.read_text(encoding="utf-8")
        studio_html = studio.read_text(encoding="utf-8")

        # Unique IDs on guide page
        ids = re.findall(r'\bid="([^"]+)"', guide_html)
        self.assertEqual(len(ids), len(set(ids)), "Duplicate id attributes in s3-comms-satcom-guide.html")

        # Internal fragment links on guide page resolve
        id_set = set(ids)
        for frag in re.findall(r'href="#([^"]+)"', guide_html):
            self.assertIn(frag, id_set, f"Broken fragment #{frag} in s3-comms-satcom-guide.html")

        # Studio links to all new deliverables
        for rel in (
            "demos/s3/coverage/sabino-canyon/index.html",
            "demos/s3/comms-satcom/index.html",
            "s3-comms-satcom-guide.html",
        ):
            self.assertIn(f'href="{rel}"', studio_html)
            self.assertTrue((SITE / rel).is_file(), f"Missing target file {rel}")


if __name__ == "__main__":
    unittest.main()
