"""Automated verification for the Sabino Canyon 3D coverage and RF Comms & SATCOM demos."""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse

from generate_comms_satcom_demo import _r, compute_payload_sha256
from verify_s3_studio import HOUSE_LABEL, PRIVATE_TEXT

SITE = Path(__file__).resolve().parents[1]

URL_RE = re.compile(r"https?://[^\"'\s<>)]+")
SCRIPT_RE = re.compile(r"<script(?:\s+[^>]*)?>(.*?)</script>", re.S)
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _check_inline_scripts_with_node(test: unittest.TestCase, html: str, label: str) -> None:
    node = shutil.which("node")
    test.assertIsNotNone(node, "Node.js is required to syntax-check inline demo scripts")
    checked = 0
    for idx, body in enumerate(SCRIPT_RE.findall(html)):
        stripped = body.strip()
        if not stripped or stripped.startswith("{"):
            continue
        checked += 1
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
    test.assertGreater(checked, 0, f"No executable inline <script> found in {label}")


class NewS3DemosTest(unittest.TestCase):
    def test_generator_rejects_nonfinite_values(self):
        for bad in (float("nan"), float("inf"), float("-inf"), True, "1.0"):
            with self.assertRaises(ValueError):
                _r(bad)  # type: ignore[arg-type]
        self.assertEqual(_r(1.23456, 3), 1.235)

    def test_sabino_canyon_coverage_demo_safety_audit_and_odbl(self):
        sabino_dir = SITE / "demos/s3/coverage/sabino-canyon"
        page = sabino_dir / "index.html"
        audit_path = sabino_dir / "terrain-audit.json"
        osm_path = sabino_dir / "osm-derivative.geojson"

        self.assertTrue(page.is_file(), "Sabino Canyon coverage page is missing")
        self.assertTrue(audit_path.is_file(), "Sabino Canyon terrain-audit.json is missing")
        self.assertTrue(osm_path.is_file(), "Sabino Canyon osm-derivative.geojson is missing")

        html = page.read_text(encoding="utf-8")
        audit_text = audit_path.read_text(encoding="utf-8")
        osm_text = osm_path.read_text(encoding="utf-8")

        for name, text in (("index.html", html), ("terrain-audit.json", audit_text), ("osm-derivative.geojson", osm_text)):
            self.assertEqual(PRIVATE_TEXT.findall(text), [], f"Leaked local path or email in Sabino {name}")
            self.assertEqual(HOUSE_LABEL.findall(text), [], f"House-numbered address found in Sabino {name}")

        self.assertIsNone(re.search(r"serviceWorker\s*\.\s*register\s*\(", html))
        self.assertIn("../../vendor/cesium-1.119.0/Cesium.js", html)
        self.assertIn("../../../../s3-studio.html", html)
        self.assertIn("../../../../s3-coverage-guide.html", html)
        self.assertIn('href="terrain-audit.json"', html)
        self.assertIn('href="osm-derivative.geojson"', html)
        self.assertIn("USGS", html)
        self.assertIn("OpenStreetMap", html)
        self.assertIn("ODbL", html)

        allowed_hosts = {"basemap.nationalmap.gov", "opendatacommons.org", "www.openstreetmap.org"}
        for raw in URL_RE.findall(html):
            host = urlparse(raw).hostname
            self.assertIn(host, allowed_hosts, f"Unexpected external host in Sabino Canyon demo: {raw}")

        # Verify embedded provenance matches companion terrain-audit.json and osm-derivative.geojson
        m = re.search(r'<script id="studio-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m)
        studio = json.loads(m.group(1).replace("<\\/", "</"))
        prov = studio["geo"]["site_provenance"]
        audit = json.loads(audit_text)
        osm = json.loads(osm_text)

        self.assertEqual(prov["bundle_id"], audit["bundle_id"])
        self.assertEqual(prov["terrain_audit"]["audit_digest"], audit["audit_digest"])
        self.assertRegex(audit["audit_digest"], SHA256_RE)
        self.assertEqual(audit["vertical_datum_disclosure"]["stored_vertical_datum"], "NAVD88")
        self.assertFalse(audit["vertical_datum_disclosure"]["heights_converted_to_ellipsoidal"])
        self.assertEqual(audit["summary"]["total_marks"], 6)
        self.assertEqual(audit["summary"]["five_gps_obs_marks_count"], 5)
        self.assertAlmostEqual(audit["summary"]["five_gps_obs_marks_rmse_m"], 0.3554, places=3)
        self.assertAlmostEqual(audit["summary"]["all_six_marks_rmse_m"], 3.5057, places=3)
        self.assertIn("does not establish accuracy across the entire terrain grid", audit["scope_disclaimer"])

        self.assertEqual(osm["type"], "FeatureCollection")
        self.assertEqual(osm["feature_counts"]["buildings"], len(studio["geo"]["buildings"]))
        self.assertEqual(osm["feature_counts"]["roads"], len(studio["geo"]["roads"]))
        self.assertEqual(
            prov["odbl_derivative_data"]["sha256"],
            hashlib.sha256(osm_path.read_bytes()).hexdigest(),
        )

        _check_inline_scripts_with_node(self, html, "sabino")

    def test_comms_satcom_explorer_provenance_nulls_and_civilian_scope(self):
        demo_dir = SITE / "demos/s3/comms-satcom"
        page = demo_dir / "index.html"
        manifest_path = demo_dir / "manifest.json"
        self.assertTrue(page.is_file(), "Comms & SATCOM explorer page is missing")
        self.assertTrue(manifest_path.is_file(), "Comms & SATCOM manifest.json is missing")

        html = page.read_text(encoding="utf-8")
        manifest_text = manifest_path.read_text(encoding="utf-8")
        for name, text in (("index.html", html), ("manifest.json", manifest_text)):
            self.assertEqual(PRIVATE_TEXT.findall(text), [], f"Leaked local path or email in Comms/SATCOM {name}")
            self.assertEqual(HOUSE_LABEL.findall(text), [], f"House-numbered address found in Comms/SATCOM {name}")

        self.assertEqual(URL_RE.findall(html), [], "Comms/SATCOM demo must be zero-CDN / zero external URLs")
        self.assertIsNone(re.search(r"serviceWorker\s*\.\s*register\s*\(", html))
        self.assertNotRegex(html, re.compile(r"\bjammer\b|\bjamming\b|power\s+robbing", re.I))

        self.assertIn('href="../../../s3-studio.html"', html)
        self.assertIn('href="../../../s3-comms-satcom-guide.html"', html)
        self.assertIn('href="manifest.json"', html)

        m = re.search(r'<script id="comms-satcom-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m, "Missing embedded comms-satcom-data JSON")
        data = json.loads(m.group(1).replace("<\\/", "</"))
        manifest = json.loads(manifest_text)

        # Verifiable full provenance + independent SHA-256 recomputation
        prov = data["provenance"]
        self.assertEqual(prov["source_repo"], "chatterguru-radar-eccm-sandbox")
        self.assertRegex(prov["source_commit"], FULL_SHA_RE)
        self.assertTrue(prov["source_tree_clean"])
        self.assertRegex(prov["payload_sha256"], SHA256_RE)
        self.assertEqual(compute_payload_sha256(data), prov["payload_sha256"])

        self.assertEqual(manifest["source_commit"], prov["source_commit"])
        self.assertTrue(manifest["source_tree_clean"])
        self.assertEqual(manifest["payload_sha256"], prov["payload_sha256"])
        self.assertEqual(manifest["html_sha256"], hashlib.sha256(page.read_bytes()).hexdigest())

        for key in ("leo_550", "leo_1200", "meo_8062", "geo_101w"):
            self.assertIn(key, data["orbits"])
        self.assertIn("arid_sw|ka_20|0.01", data["link_budget"]["sweeps"])
        self.assertIn("temperate_ma|ka_20|0.01", data["link_budget"]["sweeps"])
        self.assertIn("S.580|2.4|12", data["coordination"]["asi"])
        self.assertIn("twta_backoff", data["coordination"])
        self.assertIn("uma|3.5", data["tr38901"]["curves"])

        # Explicit null metadata semantics (no silent coercion to 0.0)
        self.assertIsNone(data["tr38901"]["curves"]["inh|3.5"]["breakpoint_m"])
        self.assertIsNotNone(data["tr38901"]["curves"]["uma|3.5"]["breakpoint_m"])
        for nlos in ("TDL-A", "TDL-B", "TDL-C"):
            case = data["tdl"]["cases"][f"{nlos}|100"]
            self.assertEqual(case["fading_type"], "rayleigh_nlos")
            self.assertIsNone(case["k_factor_db"], f"{nlos} must export null k_factor_db, not 0.0")
        for los in ("TDL-D", "TDL-E"):
            case = data["tdl"]["cases"][f"{los}|100"]
            self.assertEqual(case["fading_type"], "rician_los")
            self.assertIsInstance(case["k_factor_db"], float)
            self.assertGreater(case["k_factor_db"], 0.0)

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
        _check_inline_scripts_with_node(self, html, "comms_satcom")

    def test_guide_studio_and_sw_cache_eviction(self):
        guide = SITE / "s3-comms-satcom-guide.html"
        studio = SITE / "s3-studio.html"
        sw = SITE / "sw.js"

        guide_html = guide.read_text(encoding="utf-8")
        studio_html = studio.read_text(encoding="utf-8")
        sw_js = sw.read_text(encoding="utf-8")

        # Civilian release boundary on public guide & studio cards
        self.assertNotRegex(guide_html, re.compile(r"\bjammer\b|\bjamming\b|power\s+robbing", re.I))
        self.assertNotRegex(studio_html, re.compile(r"\bjammer\b|\bjamming\b|power\s+robbing", re.I))

        # Qualified Sabino Canyon accuracy disclosure on s3-studio.html
        self.assertIn("0.355 m RMSE", studio_html)
        self.assertIn("3.506 m RMSE", studio_html)
        self.assertIn("unconverted NAVD88", studio_html)
        self.assertIn("do not validate grid-wide terrain accuracy", studio_html)

        # Unique IDs and valid fragments in guide
        ids = re.findall(r'\bid="([^"]+)"', guide_html)
        self.assertEqual(len(ids), len(set(ids)), "Duplicate id attributes in s3-comms-satcom-guide.html")
        id_set = set(ids)
        for frag in re.findall(r'href="#([^"]+)"', guide_html):
            self.assertIn(frag, id_set, f"Broken fragment #{frag} in s3-comms-satcom-guide.html")

        # All new deliverables resolve from s3-studio.html
        for rel in (
            "demos/s3/coverage/sabino-canyon/index.html",
            "demos/s3/coverage/sabino-canyon/terrain-audit.json",
            "demos/s3/coverage/sabino-canyon/osm-derivative.geojson",
            "demos/s3/comms-satcom/index.html",
            "demos/s3/comms-satcom/manifest.json",
            "s3-comms-satcom-guide.html",
        ):
            self.assertIn(f'href="{rel}"', studio_html)
            self.assertTrue((SITE / rel).is_file(), f"Missing target file {rel}")

        # Service worker version bumped & coverage excluded from page cache
        self.assertIn("path.startsWith('/demos/s3/coverage/')", sw_js)
        self.assertNotIn("const VERSION = 'cg-app-2026-11-20b';", sw_js)
        self.assertRegex(sw_js, r"const VERSION = 'cg-app-2026-12-\d{2}[a-z]';")


if __name__ == "__main__":
    unittest.main()
