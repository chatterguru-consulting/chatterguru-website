"""Checks for the satellite link lab (demos/s3/satlink-pyodide): opt-in, verified files, same limits as Python."""

import hashlib
import json
from pathlib import Path
import re
import sys
import unittest

SITE = Path(__file__).resolve().parents[1]
LAB = SITE / "demos/s3/satlink-pyodide"
sys.path.insert(0, str(SITE / "tools"))
from test_s3_workbench import HOUSE_LABEL, PRIVATE_TEXT, URL_RE, served_name  # noqa: E402


class SatlinkLab(unittest.TestCase):
    def test_nothing_external_before_opt_in(self):
        for name in ("index.html", "lab.js"):
            urls = [u for u in URL_RE.findall((LAB / name).read_text(encoding="utf-8")) if "www.w3.org" not in str(u)]
            self.assertEqual(urls, [], name)
        self.assertNotIn("autostart", (LAB / "lab.js").read_text(encoding="utf-8"))

    def test_every_published_file_is_listed_hashed_and_free_of_private_text(self):
        manifest = json.loads((LAB / "pkg/package_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["profile"], "civilian_satcom")
        self.assertTrue(manifest["source_tree_clean"])
        listed = {served_name(rel): sha for rel, sha in manifest["file_sha256"].items() if rel.startswith("src/")}
        served = {p.relative_to(LAB / "pkg").as_posix() for p in (LAB / "pkg/src").rglob("*") if p.is_file()}
        self.assertEqual(served, set(listed))
        for rel, sha in listed.items():
            self.assertEqual(hashlib.sha256((LAB / "pkg" / rel).read_bytes()).hexdigest(), sha, rel)
        for path in LAB.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                self.assertEqual(PRIVATE_TEXT.findall(text), [], path.name)
                self.assertEqual(HOUSE_LABEL.findall(text), [], path.name)
        self.assertFalse([p for p in served if re.search(r"interference|jam|/ew/", p)])

    def test_slider_limits_match_the_python_limits(self):
        source = (LAB / "pkg/src/sensor_scenario_studio/satcom/link_web_reference.py").read_text(encoding="utf-8")
        python = {name: (float(lo), float(hi)) for name, lo, hi in
                  re.findall(r'^    "(\w+)": \([-\d.]+, ([-\d.]+), ([-\d.]+)\),$', source, re.M)}
        page = {name: (float(lo), float(hi)) for name, lo, hi in
                re.findall(r'\{ id: "(\w+)".*?min: ([-\d.]+), max: ([-\d.]+)', (LAB / "lab.js").read_text(encoding="utf-8"))}
        self.assertEqual(len(python), 13)
        self.assertEqual(page, python)

    def test_workbench_menu_opens_the_lab(self):
        self.assertIn('"demos/s3/satlink-pyodide/index.html?embed=1"', (SITE / "assets/s3-workbench.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
