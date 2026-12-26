"""Refresh the Python package inside the satellite link lab (demos/s3/satlink-pyodide/pkg).

Runs the radar repository's allow-list builder (``--profile civilian_satcom``), checks the result with the
package's own verifier, and copies only the manifest and the Python source. The page, its script and its
worker are ordinary files in demos/s3/satlink-pyodide; edit them there.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SITE = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--radar-repo", type=Path, required=True, help="clean checkout of the S³ repository")
    ap.add_argument("--out-dir", type=Path, default=SITE / "demos/s3/satlink-pyodide")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="s3-satlink-") as tmp:
        pkg = Path(tmp) / "civilian_satcom"
        builder = args.radar_repo / "tools/build_s3_public_package.py"
        subprocess.run([sys.executable, str(builder), "--profile", "civilian_satcom", "--out", str(pkg)], check=True)
        subprocess.run([sys.executable, str(pkg / "verify_package.py")], check=True)
        manifest = json.loads((pkg / "package_manifest.json").read_text(encoding="utf-8"))
        if not manifest.get("source_tree_clean"):
            raise SystemExit("Refusing to export from a checkout with uncommitted changes")
        dest = args.out_dir / "pkg"
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        shutil.copy2(pkg / "package_manifest.json", dest)
        shutil.copytree(pkg / "src", dest / "src", ignore=shutil.ignore_patterns("__pycache__"))
        for init in list(dest.rglob("__init__.py")):
            init.rename(init.with_name("init.py"))  # GitHub Pages does not publish names starting with "_"
    print(f"satellite link lab package: commit {manifest['source_commit'][:12]}, sha256 {manifest['package_sha256'][:16]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
