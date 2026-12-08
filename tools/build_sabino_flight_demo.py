"""Build the Sabino Canyon real-terrain 3D Flight Studio dataset and manifest (Epic 2).

Reads the verified sabino_canyon_az studio-site-v2 USGS 3DEP bundle from the
radar repo's site cache (pure public-domain bare-earth elevation; zero OSM
derivative geometry), computes a smooth terrain-cleared 40 s canyon flyby path,
runs the official NOAA/NGS 6-mark control-point audit, and writes:
  - demos/s3/fly-sabino/sabino-terrain.json
  - demos/s3/fly-sabino/manifest.json
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _git_provenance(repo: Path) -> tuple[str, bool]:
    sha = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        text=True,
        stderr=subprocess.PIPE,
    ).strip().lower()
    if not FULL_SHA_RE.match(sha):
        raise RuntimeError(f"Expected 40-char git SHA from {repo}, got {sha!r}")
    dirty = subprocess.check_output(
        ["git", "-C", str(repo), "status", "--porcelain"],
        text=True,
        stderr=subprocess.PIPE,
    ).strip()
    return sha, (dirty == "")


def _r(val: float, ndigits: int = 3) -> float:
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"Non-finite numeric value: {fv!r}")
    return round(fv, ndigits)


def _bilinear_ground(grid: np.ndarray, x_min: float, y_min: float, dx: float, dy: float, east: float, north: float) -> float:
    ny, nx = grid.shape
    fx = (east - x_min) / dx
    fy = (north - y_min) / dy
    ix = int(max(0, min(nx - 2, math.floor(fx))))
    iy = int(max(0, min(ny - 2, math.floor(fy))))
    tx = max(0.0, min(1.0, fx - ix))
    ty = max(0.0, min(1.0, fy - iy))
    z00 = float(grid[iy, ix])
    z10 = float(grid[iy, ix + 1])
    z01 = float(grid[iy + 1, ix])
    z11 = float(grid[iy + 1, ix + 1])
    return (z00 * (1 - tx) + z10 * tx) * (1 - ty) + (z01 * (1 - tx) + z11 * tx) * ty


def _build_guided_canyon_route(
    grid: np.ndarray, x_min: float, y_min: float, dx: float, dy: float
) -> list[dict]:
    """Build a 40 s smooth research-aircraft flight weaving across Sabino Canyon."""
    n_steps = 201  # 0.0 to 40.0 s at 0.2 s
    dt = 0.2
    raw_pts = []
    for i in range(n_steps):
        t = i * dt
        u = t / 40.0  # 0 -> 1
        # Sweep from southwest foothills up through central Sabino Canyon toward upper northeast ridges
        east = -2450.0 + 4900.0 * u + 480.0 * math.sin(2.0 * math.pi * u * 1.35)
        north = -2350.0 + 4700.0 * u - 360.0 * math.sin(2.0 * math.pi * u * 1.10)
        g_m = _bilinear_ground(grid, x_min, y_min, dx, dy, east, north)
        # Keep smooth flight altitude with >= 220 m AGL canyon clearance
        # Check neighborhood max ground within 180 m so wings stay well clear of ridges
        local_max = g_m
        for de in (-160.0, 0.0, 160.0):
            for dn in (-160.0, 0.0, 160.0):
                local_max = max(local_max, _bilinear_ground(grid, x_min, y_min, dx, dy, east + de, north + dn))
        target_alt = local_max + 230.0
        raw_pts.append([t, east, north, target_alt, g_m])

    # Smooth altitude gently with a moving Gaussian kernel while preserving >= 185 m AGL floor
    alts = np.array([p[3] for p in raw_pts], dtype=np.float64)
    k_half = 8
    ks = np.arange(-k_half, k_half + 1)
    weights = np.exp(-0.5 * (ks / 3.8) ** 2)
    weights /= weights.sum()
    padded = np.pad(alts, (k_half, k_half), mode="edge")
    smooth_alts = np.convolve(padded, weights, mode="valid")
    for i, p in enumerate(raw_pts):
        smooth_alts[i] = max(smooth_alts[i], p[4] + 185.0)
        p[3] = float(smooth_alts[i])

    # Compute heading, pitch, airspeed, and smooth bank angle from path curvature
    samples = []
    headings = []
    for i in range(n_steps):
        i0 = max(0, i - 1)
        i1 = min(n_steps - 1, i + 1)
        de = raw_pts[i1][1] - raw_pts[i0][1]
        dn = raw_pts[i1][2] - raw_pts[i0][2]
        hdg = math.atan2(de, dn)  # 0 = North, +pi/2 = East
        headings.append(hdg)

    for i in range(n_steps):
        i0 = max(0, i - 1)
        i1 = min(n_steps - 1, i + 1)
        span_t = max((i1 - i0) * dt, dt)
        de = raw_pts[i1][1] - raw_pts[i0][1]
        dn = raw_pts[i1][2] - raw_pts[i0][2]
        dz = raw_pts[i1][3] - raw_pts[i0][3]
        horiz = math.hypot(de, dn)
        speed = math.hypot(horiz, dz) / span_t
        pitch_deg = math.degrees(math.atan2(dz, max(horiz, 1e-3)))
        # Yaw rate -> coordinated bank angle: tan(bank) = v * omega / g
        dh = math.atan2(math.sin(headings[i1] - headings[i0]), math.cos(headings[i1] - headings[i0]))
        omega = dh / span_t
        bank_deg = max(-28.0, min(28.0, math.degrees(math.atan((speed * omega) / 9.80665)) * 1.4))
        hdg_deg = (math.degrees(headings[i]) + 360.0) % 360.0
        samples.append({
            "t": _r(raw_pts[i][0], 2),
            "e": _r(raw_pts[i][1], 1),
            "n": _r(raw_pts[i][2], 1),
            "z": _r(raw_pts[i][3], 1),
            "g": _r(raw_pts[i][4], 1),
            "spd": _r(speed, 1),
            "hdg": _r(hdg_deg, 2),
            "pitch": _r(pitch_deg, 2),
            "bank": _r(bank_deg, 2),
        })
    return samples


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--radar-repo",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "chatterguru-radar-eccm-sandbox",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "demos" / "s3" / "fly-sabino",
    )
    args = ap.parse_args()

    commit_sha, tree_clean = _git_provenance(args.radar_repo)
    if not tree_clean:
        raise RuntimeError(f"Refusing to build Sabino Flight dataset from dirty radar checkout: {args.radar_repo}")

    src = str((args.radar_repo / "src").resolve())
    if src not in sys.path:
        sys.path.insert(0, src)
    from eccm_sandbox.scenario.site_audit import (
        SABINO_CANYON_NGS_CONTROL_POINTS,
        audit_site_control_points,
    )
    from eccm_sandbox.scenario.site_import import load_site

    site = load_site("sabino_canyon_az")
    audit = audit_site_control_points(site, SABINO_CANYON_NGS_CONTROL_POINTS)
    gps_marks = [mk for mk in audit["marks"] if mk.get("vert_source") == "GPS OBS"]
    gps_rmse = round(math.sqrt(sum(float(mk["residual_m"]) ** 2 for mk in gps_marks) / len(gps_marks)), 4)
    all_rmse = round(float(audit["summary"]["rmse_m"]), 4)

    # Extract 801x801 @ 10m bare-earth elevation and stride-5 to 161x161 @ 50m smooth flight mesh
    dem = site.terrain
    z_full = np.asarray(dem.elevation_grid_m, dtype=np.float32)
    stride = 5
    z_sub = z_full[::stride, ::stride]
    ny, nx = z_sub.shape
    dx = float(dem.dx_m) * stride
    dy = float(dem.dy_m) * stride
    x_min = float(dem.x_min_m)
    y_min = float(dem.y_min_m)

    if not np.all(np.isfinite(z_sub)):
        raise ValueError("Sabino Canyon DEM contains non-finite values")

    z_min_m = float(np.min(z_sub))
    z_max_m = float(np.max(z_sub))
    # Encode as uint16 decimeters relative to z_offset_m (exact to 0.1 m, ~52 KB base64)
    z_offset = math.floor(z_min_m)
    z_dm = np.rint((z_sub - z_offset) * 10.0).astype("<u2")
    z_b64 = base64.b64encode(z_dm.tobytes()).decode("ascii")

    route = _build_guided_canyon_route(z_sub, x_min, y_min, dx, dy)

    terrain_payload = {
        "schema": "s3-flight-terrain-v1",
        "site": "sabino_canyon_az",
        "title": "Sabino Canyon, Santa Catalina Foothills (Tucson, AZ)",
        "provenance": {
            "source_repo": "chatterguru-radar-eccm-sandbox",
            "source_commit": commit_sha,
            "source_tree_clean": tree_clean,
            "bundle_id": audit["bundle_id"],
            "audit_digest": audit["audit_digest"],
            "elevation_source": "USGS 3D Elevation Program (3DEP, public domain bare-earth DEM)",
            "osm_geometry_included": False,
            "vertical_datum": "NAVD88 (unconverted orthometric meters; not converted to WGS-84 ellipsoidal)",
            "five_gps_obs_marks_rmse_m": gps_rmse,
            "all_six_marks_rmse_m": all_rmse,
            "scope_disclaimer": (
                "Passive civilian terrain flight demonstration. Point-specific NOAA/NGS spot checks "
                "do not validate grid-wide terrain accuracy, and MWIR/LWIR/Range surface palettes are "
                "illustrative assumed-aspect/elevation views rather than calibrated sensor radiometry."
            ),
        },
        "grid": {
            "lat0": _r(float(site.origin.lat_deg), 6),
            "lon0": _r(float(site.origin.lon_deg), 6),
            "nx": int(nx),
            "ny": int(ny),
            "x_min_m": _r(x_min, 1),
            "y_min_m": _r(y_min, 1),
            "dx_m": _r(dx, 2),
            "dy_m": _r(dy, 2),
            "z_min_m": _r(z_min_m, 1),
            "z_max_m": _r(z_max_m, 1),
            "z_offset_m": int(z_offset),
            "z_scale_m": 0.1,
            "encoding": "uint16_le_base64",
            "z_b64": z_b64,
        },
        "guided_route": route,
    }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    terrain_path = args.out_dir / "sabino-terrain.json"
    terrain_bytes = (json.dumps(terrain_payload, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    terrain_path.write_bytes(terrain_bytes)
    terrain_sha = hashlib.sha256(terrain_bytes).hexdigest()

    manifest = {
        "schema": "s3-flight-manifest-v1",
        "site": "sabino_canyon_az",
        "source_repo": "chatterguru-radar-eccm-sandbox",
        "source_commit": commit_sha,
        "source_tree_clean": tree_clean,
        "bundle_id": audit["bundle_id"],
        "audit_digest": audit["audit_digest"],
        "five_gps_obs_marks_rmse_m": gps_rmse,
        "all_six_marks_rmse_m": all_rmse,
        "vertical_datum": "NAVD88 (unconverted orthometric meters)",
        "osm_geometry_included": False,
        "payload_file": terrain_path.name,
        "payload_sha256": terrain_sha,
        "scope": "Passive civilian 3D terrain flight preview (no radar performance or EW models)",
    }
    manifest_path = args.out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")

    print(
        f"wrote {terrain_path.name} ({len(terrain_bytes) / 1024:.1f} KB, {nx}x{ny} @ {dx:.0f} m, "
        f"relief {z_min_m:.1f}-{z_max_m:.1f} m, {len(route)} route samples) + manifest.json "
        f"[payload_sha256={terrain_sha[:16]}]"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
