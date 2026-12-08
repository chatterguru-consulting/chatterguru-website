"""Package Sabino Canyon bounded NGS terrain audit receipt and ODbL derivative GeoJSON.

Reads the Sabino Canyon 3D coverage export HTML, emits:
  - demos/s3/coverage/sabino-canyon/terrain-audit.json (bounded NGS control-point audit)
  - demos/s3/coverage/sabino-canyon/osm-derivative.geojson (actionable ODbL 1.0 derivative data offer)
and injects the bounded audit digest + actionable ODbL links into the Sabino Canyon HTML.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path


def _rmse(residuals: list[float]) -> float:
    return round(math.sqrt(sum(r * r for r in residuals) / len(residuals)), 4)


def build_osm_geojson(geo: dict) -> dict:
    features = []
    for idx, b in enumerate(geo.get("buildings") or []):
        coords = b.get("c") or []
        if len(coords) < 6 or len(coords) % 2 != 0:
            continue
        ring = [[coords[i], coords[i + 1]] for i in range(0, len(coords), 2)]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        props = {"feature_type": "building", "index": idx}
        if "h" in b:
            props["height_m"] = b["h"]
        features.append(
            {
                "type": "Feature",
                "properties": props,
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        )
    for idx, r in enumerate(geo.get("roads") or []):
        coords = r.get("c") or []
        if len(coords) < 4 or len(coords) % 2 != 0:
            continue
        line = [[coords[i], coords[i + 1]] for i in range(0, len(coords), 2)]
        props = {"feature_type": "road", "index": idx}
        if "k" in r:
            props["road_class"] = r["k"]
        features.append(
            {
                "type": "Feature",
                "properties": props,
                "geometry": {"type": "LineString", "coordinates": line},
            }
        )
    return {
        "type": "FeatureCollection",
        "name": "sabino_canyon_osm_derivative",
        "license": "ODbL 1.0 (https://opendatacommons.org/licenses/odbl/1-0/)",
        "attribution": "Map data (c) OpenStreetMap contributors (https://www.openstreetmap.org/copyright)",
        "source_bundle_id": (geo.get("site_provenance") or {}).get("bundle_id"),
        "feature_counts": {
            "buildings": len(geo.get("buildings") or []),
            "roads": len(geo.get("roads") or []),
            "total": len(features),
        },
        "features": features,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--radar-repo",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "chatterguru-radar-eccm-sandbox",
    )
    ap.add_argument(
        "--sabino-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "demos" / "s3" / "coverage" / "sabino-canyon",
    )
    args = ap.parse_args()

    html_path = args.sabino_dir / "index.html"
    html = html_path.read_text(encoding="utf-8")
    m = re.search(r'(<script id="studio-data" type="application/json">)(.*?)(</script>)', html, re.S)
    if not m:
        raise RuntimeError(f"Could not locate #studio-data JSON in {html_path}")
    data = json.loads(m.group(2))
    geo = data["geo"]
    prov = geo["site_provenance"]

    # 1. Run official NGS control-point audit from radar repo
    src = str((args.radar_repo / "src").resolve())
    if src not in sys.path:
        sys.path.insert(0, src)
    from eccm_sandbox.scenario.site_import import load_site
    from eccm_sandbox.scenario.site_audit import (
        audit_site_control_points,
        SABINO_CANYON_NGS_CONTROL_POINTS,
    )

    site = load_site("sabino_canyon_az")
    raw_audit = audit_site_control_points(site, SABINO_CANYON_NGS_CONTROL_POINTS)
    if raw_audit["bundle_id"] != prov["bundle_id"]:
        raise RuntimeError(
            f"Bundle ID mismatch: audit={raw_audit['bundle_id']} vs html={prov['bundle_id']}"
        )

    gps_marks = [mk for mk in raw_audit["marks"] if mk.get("vert_source") == "GPS OBS"]
    gps_rmse = _rmse([float(mk["residual_m"]) for mk in gps_marks])
    all_rmse = round(float(raw_audit["summary"]["rmse_m"]), 4)

    audit_doc = {
        "schema": raw_audit["schema"],
        "site": raw_audit["site"],
        "bundle_id": raw_audit["bundle_id"],
        "audit_digest": raw_audit["audit_digest"],
        "vertical_datum_disclosure": {
            "stored_vertical_datum": prov["vertical_datum"]["vertical_datum"],
            "geoid_model": prov["vertical_datum"]["geoid_model"],
            "heights_converted_to_ellipsoidal": prov["vertical_datum"]["heights_converted_to_ellipsoidal"],
            "note": (
                "Terrain heights are stored in unconverted NAVD88 orthometric meters "
                "(not converted to WGS-84 ellipsoidal heights)."
            ),
        },
        "grid_resolutions_m": {
            "analysis_aoi_cell_m": prov["coverage_grid"]["cell_m"],
            "display_globe_cell_m": prov["display_grid"]["cell_m"],
        },
        "summary": {
            "total_marks": raw_audit["summary"]["total_marks"],
            "evaluated_count": raw_audit["summary"]["evaluated_count"],
            "all_six_marks_rmse_m": all_rmse,
            "five_gps_obs_marks_count": len(gps_marks),
            "five_gps_obs_marks_rmse_m": gps_rmse,
            "max_abs_residual_m": raw_audit["summary"]["max_abs_residual_m"],
            "within_2sigma_count": raw_audit["summary"]["within_2sigma_count"],
            "non_gps_mark_note": (
                "Mark CZ1864 (SAHUARO) is a historical VERTCON3/rock-outcrop scaled mark "
                "with +/-10 m published uncertainty and -8.55 m residual, which drives the "
                "all-six RMSE from 0.354 m (five GPS-OBS marks) to 3.5057 m."
            ),
        },
        "scope_disclaimer": (
            "Point-specific spot-elevation agreement at six NOAA/NGS control marks checks "
            "DEM spot elevations only; it does not establish accuracy across the entire "
            "terrain grid or validate radar sensor performance."
        ),
        "marks": raw_audit["marks"],
    }
    audit_path = args.sabino_dir / "terrain-audit.json"
    audit_path.write_text(json.dumps(audit_doc, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")

    # 2. Export actionable ODbL 1.0 derivative GeoJSON
    osm_doc = build_osm_geojson(geo)
    osm_path = args.sabino_dir / "osm-derivative.geojson"
    osm_text = json.dumps(osm_doc, separators=(",", ":"), allow_nan=False) + "\n"
    osm_path.write_text(osm_text, encoding="utf-8", newline="\n")
    osm_sha = hashlib.sha256(osm_path.read_bytes()).hexdigest()

    # 3. Embed bounded audit digest & ODbL data offer into site_provenance inside index.html
    prov["terrain_audit"] = {
        "receipt_href": "terrain-audit.json",
        "audit_digest": raw_audit["audit_digest"],
        "all_six_marks_rmse_m": all_rmse,
        "five_gps_obs_marks_rmse_m": gps_rmse,
        "scope_disclaimer": audit_doc["scope_disclaimer"],
    }
    prov["odbl_derivative_data"] = {
        "href": "osm-derivative.geojson",
        "sha256": osm_sha,
        "license_url": "https://opendatacommons.org/licenses/odbl/1-0/",
        "attribution_url": "https://www.openstreetmap.org/copyright",
        "buildings": osm_doc["feature_counts"]["buildings"],
        "roads": osm_doc["feature_counts"]["roads"],
    }

    new_json = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    html = html[: m.start(2)] + new_json + html[m.end(2) :]

    # 4. Add visible actionable header links (Terrain audit + OSM data (ODbL)) if not already present
    anchor_target = '<a class="guide" href="../../../../s3-coverage-guide.html">Model guide</a>'
    extra_links = (
        '<a class="guide" href="../../../../s3-coverage-guide.html">Model guide</a>\n'
        '  <a class="guide" href="terrain-audit.json">Terrain audit</a>\n'
        '  <a class="guide" href="osm-derivative.geojson" download>OSM data (ODbL)</a>'
    )
    if 'href="terrain-audit.json"' not in html:
        if anchor_target not in html:
            raise RuntimeError("Expected Model guide header link not found in Sabino HTML")
        html = html.replace(anchor_target, extra_links, 1)

    html_path.write_text(html, encoding="utf-8", newline="\n")
    print(
        f"updated {html_path.name} + wrote {audit_path.name} (5-GPS RMSE={gps_rmse} m, "
        f"6-mark RMSE={all_rmse} m, digest={raw_audit['audit_digest'][:16]}) + "
        f"{osm_path.name} ({osm_path.stat().st_size / 1024:.1f} KB, "
        f"{osm_doc['feature_counts']['buildings']} buildings, {osm_doc['feature_counts']['roads']} roads)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
