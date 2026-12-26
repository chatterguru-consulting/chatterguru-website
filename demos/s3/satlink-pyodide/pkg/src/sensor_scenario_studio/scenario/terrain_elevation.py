"""Digital Elevation Model (DEM) and geospatial terrain surface engine.

Part of Epic #1068 (Slice STK-S1) and Issue #1069.
Fulfills candidate requirements SYRS-STK-001 and SYRS-STK-002.

Features:
- WGS-84 ellipsoidal geometry and bidirectional geodetic (lat, lon, alt) <-> ENU
  (East, North, Up) local tangent plane coordinate conversions.
- 2D Digital Elevation Model (DEM) raster grid representation with arbitrary
  spatial extent and resolution.
- High-order continuous bilinear surface height interpolation z = h(x, y).
- Analytical surface gradients, outward normal vectors (right-hand rule, z-up),
  slope angles, and azimuth aspects.
- Standard procedural terrain generators: flat reference, rolling hills,
  mountainous ridges, and urban stepped plateaus.
- Strict unclassified civilian textbook physics; zero classified/CUI data.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import os
from pathlib import Path
from typing import Any

import numpy as np

# WGS-84 Ellipsoid constants (EPSG:4326)
WGS84_A_M = 6_378_137.0  # Semi-major axis in metres
WGS84_F = 1.0 / 298.257223563  # Flattening
WGS84_B_M = WGS84_A_M * (1.0 - WGS84_F)  # Semi-minor axis in metres
WGS84_E2 = 2.0 * WGS84_F - WGS84_F**2  # First eccentricity squared
WGS84_E_PRIME2 = (WGS84_A_M**2 - WGS84_B_M**2) / (WGS84_B_M**2)  # Second eccentricity squared


@dataclass(frozen=True)
class GeodeticReferenceOrigin:
    """Geodetic reference origin for a local ENU tangent plane projection."""

    lat_deg: float
    lon_deg: float
    alt_m: float = 0.0
    name: str = "local_origin"

    def __post_init__(self) -> None:
        if not -90.0 <= self.lat_deg <= 90.0:
            raise ValueError(f"lat_deg must be in [-90, 90], got {self.lat_deg}")
        if not -180.0 <= self.lon_deg <= 180.0:
            raise ValueError(f"lon_deg must be in [-180, 180], got {self.lon_deg}")
        if not -500.0 <= self.alt_m <= 100_000.0:
            raise ValueError(f"alt_m must be in [-500, 100000], got {self.alt_m}")


def geodetic_to_ecef(lat_deg: float, lon_deg: float, alt_m: float) -> tuple[float, float, float]:
    """Convert geodetic coordinates (WGS-84) to Earth-Centered, Earth-Fixed (ECEF) coordinates."""
    phi = math.radians(lat_deg)
    lam = math.radians(lon_deg)
    sin_phi = math.sin(phi)
    cos_phi = math.cos(phi)
    sin_lam = math.sin(lam)
    cos_lam = math.cos(lam)

    n_phi = WGS84_A_M / math.sqrt(1.0 - WGS84_E2 * sin_phi**2)

    x = (n_phi + alt_m) * cos_phi * cos_lam
    y = (n_phi + alt_m) * cos_phi * sin_lam
    z = (n_phi * (1.0 - WGS84_E2) + alt_m) * sin_phi

    return (float(x), float(y), float(z))


def ecef_to_geodetic(x: float, y: float, z: float) -> tuple[float, float, float]:
    """Convert Earth-Centered, Earth-Fixed (ECEF) coordinates to geodetic (lat, lon, alt) using Bowring's method."""
    p = math.sqrt(x**2 + y**2)
    if p < 1e-6:
        lat = 90.0 if z >= 0 else -90.0
        lon = 0.0
        alt = abs(z) - WGS84_B_M
        return (lat, lon, float(alt))

    theta = math.atan2(z * WGS84_A_M, p * WGS84_B_M)
    sin_theta = math.sin(theta)
    cos_theta = math.cos(theta)

    phi = math.atan2(
        z + WGS84_E_PRIME2 * WGS84_B_M * sin_theta**3,
        p - WGS84_E2 * WGS84_A_M * cos_theta**3,
    )
    lam = math.atan2(y, x)

    sin_phi = math.sin(phi)
    n_phi = WGS84_A_M / math.sqrt(1.0 - WGS84_E2 * sin_phi**2)
    alt = p / math.cos(phi) - n_phi

    return (float(math.degrees(phi)), float(math.degrees(lam)), float(alt))


def ecef_to_geodetic_array(
    x: np.ndarray,
    y: np.ndarray,
    z: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized Bowring ECEF -> WGS-84 geodetic (lat_deg, lon_deg, alt_m)."""
    xa = np.asarray(x, dtype=np.float64)
    ya = np.asarray(y, dtype=np.float64)
    za = np.asarray(z, dtype=np.float64)
    p = np.hypot(xa, ya)
    polar = p < 1e-6
    p_safe = np.where(polar, 1.0, p)

    theta = np.arctan2(za * WGS84_A_M, p_safe * WGS84_B_M)
    sin_theta = np.sin(theta)
    cos_theta = np.cos(theta)

    phi = np.arctan2(
        za + WGS84_E_PRIME2 * WGS84_B_M * (sin_theta**3),
        p_safe - WGS84_E2 * WGS84_A_M * (cos_theta**3),
    )
    lam = np.arctan2(ya, xa)

    sin_phi = np.sin(phi)
    cos_phi = np.cos(phi)
    cos_phi_safe = np.where(np.abs(cos_phi) < 1e-12, 1.0, cos_phi)
    n_phi = WGS84_A_M / np.sqrt(1.0 - WGS84_E2 * (sin_phi**2))
    alt = p_safe / cos_phi_safe - n_phi

    lat_deg = np.where(polar, np.where(za >= 0.0, 90.0, -90.0), np.degrees(phi))
    lon_deg = np.where(polar, 0.0, np.degrees(lam))
    alt_m = np.where(polar, np.abs(za) - WGS84_B_M, alt)
    return lat_deg, lon_deg, alt_m


def ecef_delta_to_enu(dx, dy, dz, lat0_deg: float, lon0_deg: float):
    """Rotate an ECEF difference vector into local East-North-Up at a geodetic origin.

    Works on scalars or NumPy arrays (elementwise). Also rotates velocities, since the rotation is constant.
    """
    phi0 = math.radians(lat0_deg)
    lam0 = math.radians(lon0_deg)
    sin_phi0 = math.sin(phi0)
    cos_phi0 = math.cos(phi0)
    sin_lam0 = math.sin(lam0)
    cos_lam0 = math.cos(lam0)

    e = -sin_lam0 * dx + cos_lam0 * dy
    n = -sin_phi0 * cos_lam0 * dx - sin_phi0 * sin_lam0 * dy + cos_phi0 * dz
    u = cos_phi0 * cos_lam0 * dx + cos_phi0 * sin_lam0 * dy + sin_phi0 * dz
    return e, n, u


def geodetic_to_enu(
    lat_deg: float,
    lon_deg: float,
    alt_m: float,
    origin: GeodeticReferenceOrigin,
) -> tuple[float, float, float]:
    """Convert geodetic coordinates to local East-North-Up (ENU) metres relative to an origin."""
    x, y, z = geodetic_to_ecef(lat_deg, lon_deg, alt_m)
    x0, y0, z0 = geodetic_to_ecef(origin.lat_deg, origin.lon_deg, origin.alt_m)

    e, n, u = ecef_delta_to_enu(x - x0, y - y0, z - z0, origin.lat_deg, origin.lon_deg)
    return (float(e), float(n), float(u))


def enu_to_geodetic(
    e_m: float,
    n_m: float,
    u_m: float,
    origin: GeodeticReferenceOrigin,
) -> tuple[float, float, float]:
    """Convert local East-North-Up (ENU) coordinates to geodetic (lat, lon, alt) relative to an origin."""
    phi0 = math.radians(origin.lat_deg)
    lam0 = math.radians(origin.lon_deg)
    sin_phi0 = math.sin(phi0)
    cos_phi0 = math.cos(phi0)
    sin_lam0 = math.sin(lam0)
    cos_lam0 = math.cos(lam0)

    # Inverse rotation from ENU to ECEF delta
    dx = -sin_lam0 * e_m - sin_phi0 * cos_lam0 * n_m + cos_phi0 * cos_lam0 * u_m
    dy = cos_lam0 * e_m - sin_phi0 * sin_lam0 * n_m + cos_phi0 * sin_lam0 * u_m
    dz = cos_phi0 * n_m + sin_phi0 * u_m

    x0, y0, z0 = geodetic_to_ecef(origin.lat_deg, origin.lon_deg, origin.alt_m)
    return ecef_to_geodetic(x0 + dx, y0 + dy, z0 + dz)


def geodetic_to_enu_array(
    lat_deg: np.ndarray,
    lon_deg: np.ndarray,
    alt_m: np.ndarray | float,
    origin: GeodeticReferenceOrigin,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized WGS-84 geodetic -> local ENU (East, North, Up) metres."""
    phi = np.radians(np.asarray(lat_deg, dtype=np.float64))
    lam = np.radians(np.asarray(lon_deg, dtype=np.float64))
    alt = np.asarray(alt_m, dtype=np.float64)
    sin_phi = np.sin(phi)
    cos_phi = np.cos(phi)
    n_phi = WGS84_A_M / np.sqrt(1.0 - WGS84_E2 * (sin_phi**2))
    x = (n_phi + alt) * cos_phi * np.cos(lam)
    y = (n_phi + alt) * cos_phi * np.sin(lam)
    z = (n_phi * (1.0 - WGS84_E2) + alt) * sin_phi
    x0, y0, z0 = geodetic_to_ecef(origin.lat_deg, origin.lon_deg, origin.alt_m)
    return ecef_delta_to_enu(x - x0, y - y0, z - z0, origin.lat_deg, origin.lon_deg)


def enu_to_geodetic_array(
    e_m: np.ndarray,
    n_m: np.ndarray,
    u_m: np.ndarray | float,
    origin: GeodeticReferenceOrigin,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized local ENU -> WGS-84 geodetic (lat_deg, lon_deg, alt_m)."""
    ea = np.asarray(e_m, dtype=np.float64)
    na = np.asarray(n_m, dtype=np.float64)
    ua = np.asarray(u_m, dtype=np.float64)
    phi0 = math.radians(origin.lat_deg)
    lam0 = math.radians(origin.lon_deg)
    sin_phi0 = math.sin(phi0)
    cos_phi0 = math.cos(phi0)
    sin_lam0 = math.sin(lam0)
    cos_lam0 = math.cos(lam0)

    dx = -sin_lam0 * ea - sin_phi0 * cos_lam0 * na + cos_phi0 * cos_lam0 * ua
    dy = cos_lam0 * ea - sin_phi0 * sin_lam0 * na + cos_phi0 * sin_lam0 * ua
    dz = cos_phi0 * na + sin_phi0 * ua

    x0, y0, z0 = geodetic_to_ecef(origin.lat_deg, origin.lon_deg, origin.alt_m)
    return ecef_to_geodetic_array(x0 + dx, y0 + dy, z0 + dz)


SUPPORTED_VERTICAL_DATUMS = ("WGS84_ELLIPSOID", "NAVD88", "EGM2008", "EGM96", "UNKNOWN")
SUPPORTED_SURFACE_KINDS = ("DTM_BARE_EARTH", "DSM_SURFACE")
_MAX_GEOID_UNDULATION_M = 120.0  # Earth geoid undulation lies within roughly [-107, +86] m


@dataclass(frozen=True)
class VerticalDatumRecord:
    """Explicit vertical datum, geoid undulation, and surface-model contract.

    Convention: ``N = h_ellipsoidal - H_orthometric`` (geoid height above the
    WGS-84 ellipsoid in metres, negative across the conterminous US, typically
    about -30 m to -35 m in Maryland and Arizona).
    """

    vertical_datum: str
    geoid_model: str
    surface_kind: str = "DTM_BARE_EARTH"
    undulation_center_m: float | None = None
    undulation_range_m: tuple[float, float] | None = None
    heights_converted_to_ellipsoidal: bool = False
    proj_grid_filename: str | None = None

    def __post_init__(self) -> None:
        if self.vertical_datum not in SUPPORTED_VERTICAL_DATUMS:
            raise ValueError(
                f"vertical_datum must be one of {SUPPORTED_VERTICAL_DATUMS}, got {self.vertical_datum!r}"
            )
        if self.surface_kind not in SUPPORTED_SURFACE_KINDS:
            raise ValueError(
                f"surface_kind must be one of {SUPPORTED_SURFACE_KINDS}, got {self.surface_kind!r}"
            )
        if not isinstance(self.geoid_model, str) or not self.geoid_model.strip():
            raise ValueError("geoid_model must be a non-empty string")
        if self.undulation_center_m is not None:
            if (
                type(self.undulation_center_m) not in (int, float)
                or not math.isfinite(self.undulation_center_m)
                or abs(self.undulation_center_m) > _MAX_GEOID_UNDULATION_M
            ):
                raise ValueError(
                    f"undulation_center_m must be finite within +/-{_MAX_GEOID_UNDULATION_M} m, "
                    f"got {self.undulation_center_m!r}"
                )
        if self.undulation_range_m is not None:
            if len(self.undulation_range_m) != 2:
                raise ValueError("undulation_range_m must be a (min_m, max_m) pair")
            lo, hi = self.undulation_range_m
            if (
                type(lo) not in (int, float)
                or type(hi) not in (int, float)
                or not (math.isfinite(lo) and math.isfinite(hi))
                or lo > hi
                or abs(lo) > _MAX_GEOID_UNDULATION_M
                or abs(hi) > _MAX_GEOID_UNDULATION_M
            ):
                raise ValueError(f"invalid undulation_range_m: {self.undulation_range_m!r}")
            if self.undulation_center_m is not None and not (lo - 1e-6 <= self.undulation_center_m <= hi + 1e-6):
                raise ValueError("undulation_center_m must lie within undulation_range_m")
        if self.vertical_datum == "WGS84_ELLIPSOID":
            if self.undulation_center_m not in (None, 0.0):
                raise ValueError("WGS84_ELLIPSOID must have undulation_center_m == 0.0 or None")
        if self.heights_converted_to_ellipsoidal and self.undulation_center_m is None:
            raise ValueError("heights_converted_to_ellipsoidal=True requires a recorded undulation_center_m")

    def orthometric_to_ellipsoidal_m(self, orthometric_m: float | np.ndarray) -> float | np.ndarray:
        """Convert orthometric height H to WGS-84 ellipsoidal height h = H + N."""
        if self.undulation_center_m is None:
            raise ValueError("Cannot convert heights without a recorded geoid undulation.")
        return orthometric_m + self.undulation_center_m

    def ellipsoidal_to_orthometric_m(self, ellipsoidal_m: float | np.ndarray) -> float | np.ndarray:
        """Convert WGS-84 ellipsoidal height h to orthometric height H = h - N."""
        if self.undulation_center_m is None:
            raise ValueError("Cannot convert heights without a recorded geoid undulation.")
        return ellipsoidal_m - self.undulation_center_m

    def to_dict(self) -> dict[str, Any]:
        return {
            "vertical_datum": self.vertical_datum,
            "geoid_model": self.geoid_model,
            "surface_kind": self.surface_kind,
            "undulation_center_m": (
                round(float(self.undulation_center_m), 4)
                if self.undulation_center_m is not None
                else None
            ),
            "undulation_range_m": (
                [round(float(self.undulation_range_m[0]), 4), round(float(self.undulation_range_m[1]), 4)]
                if self.undulation_range_m is not None
                else None
            ),
            "heights_converted_to_ellipsoidal": bool(self.heights_converted_to_ellipsoidal),
            "proj_grid_filename": self.proj_grid_filename,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> VerticalDatumRecord:
        if not isinstance(payload, dict):
            raise ValueError("vertical_datum record must be a JSON object")
        rng = payload.get("undulation_range_m")
        return cls(
            vertical_datum=str(payload["vertical_datum"]),
            geoid_model=str(payload["geoid_model"]),
            surface_kind=str(payload.get("surface_kind", "DTM_BARE_EARTH")),
            undulation_center_m=(
                float(payload["undulation_center_m"])
                if payload.get("undulation_center_m") is not None
                else None
            ),
            undulation_range_m=(float(rng[0]), float(rng[1])) if rng is not None else None,
            heights_converted_to_ellipsoidal=bool(payload.get("heights_converted_to_ellipsoidal", False)),
            proj_grid_filename=(
                str(payload["proj_grid_filename"])
                if payload.get("proj_grid_filename") is not None
                else None
            ),
        )


_DATUM_TO_COMPOUND_EPSG = {
    "NAVD88": ("EPSG:5498", "GEOID18", "us_noaa_g2018u0.tif"),
    "EGM2008": ("EPSG:9518", "EGM2008", "us_nga_egm08_25.tif"),
    "EGM96": ("EPSG:9707", "EGM96", "us_nga_egm96_15.tif"),
}


def compute_geoid_undulation_record(
    lat_deg: float,
    lon_deg: float,
    half_size_m: float,
    *,
    vertical_datum: str,
    surface_kind: str = "DTM_BARE_EARTH",
    heights_converted_to_ellipsoidal: bool = False,
    declared_undulation_m: float | None = None,
    declared_undulation_range_m: tuple[float, float] | None = None,
    geoid_model: str | None = None,
    proj_grid_dir: Path | None = None,
) -> VerticalDatumRecord:
    """Resolve an offline VerticalDatumRecord with centre & box-range undulation.

    Never enables PROJ networking. Uses either:
    1. ``WGS84_ELLIPSOID`` (exact 0.0 m undulation);
    2. an explicitly declared ``declared_undulation_m`` (for offline tests or
       environments without cached PROJ geoid TIFF grids); or
    3. locally cached PROJ vertical grids (e.g. ``us_noaa_g2018u0.tif`` or
       ``us_nga_egm08_25.tif`` in ``proj_grid_dir``) via optional ``pyproj``.
    """
    if vertical_datum not in SUPPORTED_VERTICAL_DATUMS:
        raise ValueError(f"Unsupported vertical_datum: {vertical_datum!r}")
    if not math.isfinite(half_size_m) or half_size_m < 0.0:
        raise ValueError(f"half_size_m must be finite and non-negative, got {half_size_m!r}")
    if vertical_datum == "WGS84_ELLIPSOID":
        return VerticalDatumRecord(
            vertical_datum="WGS84_ELLIPSOID",
            geoid_model=geoid_model or "none",
            surface_kind=surface_kind,
            undulation_center_m=0.0,
            undulation_range_m=(0.0, 0.0),
            heights_converted_to_ellipsoidal=True,
            proj_grid_filename=None,
        )
    if declared_undulation_m is not None:
        center = float(declared_undulation_m)
        rng = declared_undulation_range_m if declared_undulation_range_m is not None else (center, center)
        return VerticalDatumRecord(
            vertical_datum=vertical_datum,
            geoid_model=geoid_model or "declared_offset",
            surface_kind=surface_kind,
            undulation_center_m=center,
            undulation_range_m=(float(rng[0]), float(rng[1])),
            heights_converted_to_ellipsoidal=heights_converted_to_ellipsoidal,
            proj_grid_filename=None,
        )
    if vertical_datum not in _DATUM_TO_COMPOUND_EPSG:
        raise ValueError(
            f"vertical_datum={vertical_datum!r} requires declared_undulation_m or a supported datum."
        )
    compound_epsg, default_model, grid_name = _DATUM_TO_COMPOUND_EPSG[vertical_datum]
    if proj_grid_dir is not None:
        grid_path = Path(proj_grid_dir) / grid_name
        if not grid_path.is_file():
            raise ValueError(
                f"Offline PROJ geoid grid {grid_name!r} not found in {proj_grid_dir}. "
                "Cache the grid locally or pass declared_undulation_m explicitly."
            )
    try:
        from pyproj import Transformer, datadir, network
    except ImportError as exc:
        raise RuntimeError(
            "Geoid undulation lookup requires the optional geospatial extra: pip install '.[geospatial]'"
        ) from exc
    if network.is_network_enabled():
        raise ValueError("Offline geoid lookup requires PROJ network access disabled.")

    prev_proj_network = os.environ.get("PROJ_NETWORK")
    os.environ["PROJ_NETWORK"] = "OFF"
    try:
        if proj_grid_dir is not None:
            datadir.append_data_dir(str(Path(proj_grid_dir)))
        transformer = Transformer.from_crs(
            compound_epsg,
            "EPSG:4979",  # WGS 84 3D ellipsoidal
            always_xy=True,
            allow_ballpark=False,
            only_best=True,
        )
        origin = GeodeticReferenceOrigin(lat_deg=lat_deg, lon_deg=lon_deg, alt_m=0.0, name="geoid_probe")
        hs = max(0.0, float(half_size_m))
        probe_e = np.array([0.0, -hs, hs, -hs, hs], dtype=np.float64)
        probe_n = np.array([0.0, -hs, -hs, hs, hs], dtype=np.float64)
        lats, lons, _ = enu_to_geodetic_array(probe_e, probe_n, 0.0, origin)
        _, _, h_ellip = transformer.transform(lons, lats, np.zeros_like(lats), errcheck=True)
        h_arr = np.asarray(h_ellip, dtype=np.float64)
        if not np.all(np.isfinite(h_arr)) or np.allclose(h_arr, 0.0):
            raise ValueError(
                f"Offline PROJ transform for {vertical_datum} produced no geoid shift; "
                f"ensure {grid_name} is cached locally or pass declared_undulation_m."
            )
        return VerticalDatumRecord(
            vertical_datum=vertical_datum,
            geoid_model=geoid_model or default_model,
            surface_kind=surface_kind,
            undulation_center_m=float(h_arr[0]),
            undulation_range_m=(float(h_arr.min()), float(h_arr.max())),
            heights_converted_to_ellipsoidal=heights_converted_to_ellipsoidal,
            proj_grid_filename=grid_name,
        )
    finally:
        if prev_proj_network is None:
            os.environ.pop("PROJ_NETWORK", None)
        else:
            os.environ["PROJ_NETWORK"] = prev_proj_network


@dataclass
class DigitalElevationModel:
    """2D raster grid representing a digital elevation terrain model."""

    origin: GeodeticReferenceOrigin
    x_min_m: float
    x_max_m: float
    y_min_m: float
    y_max_m: float
    dx_m: float
    dy_m: float
    elevation_grid_m: np.ndarray  # Shape: (ny, nx)
    terrain_name: str = "synthetic_terrain"
    nodata_mask: np.ndarray | None = None  # Optional bool (ny, nx): True = NoData / invalid

    def __post_init__(self) -> None:
        if self.x_max_m <= self.x_min_m:
            raise ValueError("x_max_m must be strictly greater than x_min_m")
        if self.y_max_m <= self.y_min_m:
            raise ValueError("y_max_m must be strictly greater than y_min_m")
        if self.dx_m <= 0.0 or self.dy_m <= 0.0:
            raise ValueError("dx_m and dy_m must be strictly positive")
        ny, nx = self.elevation_grid_m.shape
        expected_nx = int(round((self.x_max_m - self.x_min_m) / self.dx_m)) + 1
        expected_ny = int(round((self.y_max_m - self.y_min_m) / self.dy_m)) + 1
        if nx != expected_nx or ny != expected_ny:
            raise ValueError(
                f"grid dimensions ({ny}, {nx}) do not match expected ({expected_ny}, {expected_nx})"
            )
        if self.nodata_mask is not None:
            mask = np.asarray(self.nodata_mask)
            if mask.dtype != np.dtype(bool) or mask.shape != (ny, nx):
                raise ValueError(
                    f"nodata_mask must be boolean with shape {(ny, nx)}, got {mask.dtype} {mask.shape}"
                )

    @property
    def nx(self) -> int:
        return int(self.elevation_grid_m.shape[1])

    @property
    def ny(self) -> int:
        return int(self.elevation_grid_m.shape[0])

    @property
    def known_cells(self) -> np.ndarray:
        """True where the grid holds a height, False where it has a gap (NoData)."""
        known = np.isfinite(np.asarray(self.elevation_grid_m, dtype=np.float64))
        return known if self.nodata_mask is None else known & ~np.asarray(self.nodata_mask, dtype=bool)

    @property
    def content_digest(self) -> str:
        """SHA-256 digest of grid dimensions, bounds, and elevation array."""
        h = hashlib.sha256()
        meta = f"{self.x_min_m}:{self.x_max_m}:{self.y_min_m}:{self.y_max_m}:{self.dx_m}:{self.dy_m}:{self.terrain_name}"
        h.update(meta.encode("utf-8"))
        h.update(self.elevation_grid_m.tobytes())
        return h.hexdigest()

    def elevation_at(self, x_m: float, y_m: float) -> float:
        """Continuous bilinear interpolation of terrain elevation at local (x, y) coordinates."""
        # Clamp coordinates to grid boundary to avoid edge out-of-bounds
        x_clamped = max(self.x_min_m, min(self.x_max_m, float(x_m)))
        y_clamped = max(self.y_min_m, min(self.y_max_m, float(y_m)))

        # Find floating index
        gx = (x_clamped - self.x_min_m) / self.dx_m
        gy = (y_clamped - self.y_min_m) / self.dy_m

        ix = int(math.floor(gx))
        iy = int(math.floor(gy))

        # Clamp indices
        ix = min(ix, self.nx - 2) if self.nx > 1 else 0
        iy = min(iy, self.ny - 2) if self.ny > 1 else 0

        fx = gx - ix
        fy = gy - iy

        # 4 surrounding points (strictly guarded on right/top edges)
        ix1 = min(ix + 1, self.nx - 1)
        iy1 = min(iy + 1, self.ny - 1)
        w00 = (1.0 - fx) * (1.0 - fy)
        w01 = fx * (1.0 - fy)
        w10 = (1.0 - fx) * fy
        w11 = fx * fy
        if self.nodata_mask is not None:
            m = self.nodata_mask
            if (
                (w00 > 0.0 and bool(m[iy, ix]))
                or (w01 > 0.0 and bool(m[iy, ix1]))
                or (w10 > 0.0 and bool(m[iy1, ix]))
                or (w11 > 0.0 and bool(m[iy1, ix1]))
            ):
                return float("nan")
        z00 = float(self.elevation_grid_m[iy, ix])
        z01 = float(self.elevation_grid_m[iy, ix1])
        z10 = float(self.elevation_grid_m[iy1, ix])
        z11 = float(self.elevation_grid_m[iy1, ix1])

        # Bilinear interpolation
        z = w00 * z00 + w01 * z01 + w10 * z10 + w11 * z11
        return float(z)

    def surface_gradient_at(self, x_m: float, y_m: float) -> tuple[float, float]:
        """Compute surface gradients (dz/dx, dz/dy) using central difference."""
        step = min(self.dx_m, self.dy_m) * 0.5
        z_xp = self.elevation_at(x_m + step, y_m)
        z_xm = self.elevation_at(x_m - step, y_m)
        dz_dx = (z_xp - z_xm) / (2.0 * step)

        z_yp = self.elevation_at(x_m, y_m + step)
        z_ym = self.elevation_at(x_m, y_m - step)
        dz_dy = (z_yp - z_ym) / (2.0 * step)

        return (float(dz_dx), float(dz_dy))

    def surface_normal_at(self, x_m: float, y_m: float) -> tuple[float, float, float]:
        """Compute outward unit normal vector (nx, ny, nz) with right-hand rule (z-up)."""
        dz_dx, dz_dy = self.surface_gradient_at(x_m, y_m)
        # Normal vector to surface z = h(x, y) is (-dz/dx, -dz/dy, 1) normalized
        nx = -dz_dx
        ny = -dz_dy
        nz = 1.0
        mag = math.sqrt(nx**2 + ny**2 + nz**2)
        return (float(nx / mag), float(ny / mag), float(nz / mag))

    def slope_angle_deg(self, x_m: float, y_m: float) -> float:
        """Compute terrain slope angle in degrees relative to the horizontal plane."""
        _, _, nz = self.surface_normal_at(x_m, y_m)
        nz = max(-1.0, min(1.0, nz))
        return float(math.degrees(math.acos(nz)))

    def aspect_angle_deg(self, x_m: float, y_m: float) -> float:
        """Compute terrain aspect (downhill direction clockwise from North in degrees)."""
        dz_dx, dz_dy = self.surface_gradient_at(x_m, y_m)
        if abs(dz_dx) < 1e-6 and abs(dz_dy) < 1e-6:
            return 0.0  # Flat terrain has undefined aspect; return 0.0
        # Downhill gradient is (-dz/dx, -dz/dy)
        aspect = math.degrees(math.atan2(-dz_dx, -dz_dy))
        return float((aspect + 360.0) % 360.0)


def create_flat_terrain(
    extent_m: float = 20_000.0,
    resolution_m: float = 100.0,
    base_elevation_m: float = 0.0,
    origin: GeodeticReferenceOrigin | None = None,
) -> DigitalElevationModel:
    """Create a canonical flat terrain reference DEM."""
    if origin is None:
        origin = GeodeticReferenceOrigin(39.11, -77.17, base_elevation_m, "King_Farm_Ref")

    half = extent_m / 2.0
    nx = int(round(extent_m / resolution_m)) + 1
    ny = int(round(extent_m / resolution_m)) + 1
    grid = np.full((ny, nx), base_elevation_m, dtype=np.float64)

    return DigitalElevationModel(
        origin=origin,
        x_min_m=-half,
        x_max_m=half,
        y_min_m=-half,
        y_max_m=half,
        dx_m=resolution_m,
        dy_m=resolution_m,
        elevation_grid_m=grid,
        terrain_name="flat_reference",
    )


def create_rolling_hills_terrain(
    extent_m: float = 20_000.0,
    resolution_m: float = 100.0,
    amplitude_m: float = 120.0,
    wavelength_m: float = 3_000.0,
    base_elevation_m: float = 50.0,
    origin: GeodeticReferenceOrigin | None = None,
) -> DigitalElevationModel:
    """Create a realistic undulating rolling hills DEM."""
    if origin is None:
        origin = GeodeticReferenceOrigin(39.11, -77.17, base_elevation_m, "King_Farm_Ref")

    half = extent_m / 2.0
    x = np.linspace(-half, half, int(round(extent_m / resolution_m)) + 1)
    y = np.linspace(-half, half, int(round(extent_m / resolution_m)) + 1)
    xx, yy = np.meshgrid(x, y)

    k1 = 2.0 * math.pi / wavelength_m
    k2 = 2.0 * math.pi / (wavelength_m * 1.618)
    grid = base_elevation_m + amplitude_m * 0.6 * np.sin(k1 * xx) * np.cos(k1 * yy) + amplitude_m * 0.4 * np.sin(k2 * xx + 0.5 * k2 * yy)

    return DigitalElevationModel(
        origin=origin,
        x_min_m=-half,
        x_max_m=half,
        y_min_m=-half,
        y_max_m=half,
        dx_m=resolution_m,
        dy_m=resolution_m,
        elevation_grid_m=grid.astype(np.float64),
        terrain_name="rolling_hills",
    )


def create_mountain_ridge_terrain(
    extent_m: float = 20_000.0,
    resolution_m: float = 100.0,
    peak_height_m: float = 650.0,
    ridge_sigma_m: float = 1_800.0,
    base_elevation_m: float = 100.0,
    origin: GeodeticReferenceOrigin | None = None,
) -> DigitalElevationModel:
    """Create a prominent mountain ridge DEM for testing line-of-sight obscuration."""
    if origin is None:
        origin = GeodeticReferenceOrigin(39.11, -77.17, base_elevation_m, "King_Farm_Ref")

    half = extent_m / 2.0
    x = np.linspace(-half, half, int(round(extent_m / resolution_m)) + 1)
    y = np.linspace(-half, half, int(round(extent_m / resolution_m)) + 1)
    xx, yy = np.meshgrid(x, y)

    # Ridge running along North-South (x=0) with secondary spur
    dist_ridge = np.abs(xx)
    ridge_profile = peak_height_m * np.exp(-0.5 * (dist_ridge / ridge_sigma_m)**2)
    # Add peak variation along y
    y_mod = 0.8 + 0.2 * np.cos(2.0 * math.pi * yy / 6000.0)
    grid = base_elevation_m + ridge_profile * y_mod

    return DigitalElevationModel(
        origin=origin,
        x_min_m=-half,
        x_max_m=half,
        y_min_m=-half,
        y_max_m=half,
        dx_m=resolution_m,
        dy_m=resolution_m,
        elevation_grid_m=grid.astype(np.float64),
        terrain_name="mountain_ridge",
    )


def create_urban_plateau_terrain(
    extent_m: float = 10_000.0,
    resolution_m: float = 50.0,
    plateau_height_m: float = 45.0,
    base_elevation_m: float = 80.0,
    origin: GeodeticReferenceOrigin | None = None,
) -> DigitalElevationModel:
    """Create an urban plateau DEM with terraced elevation steps."""
    if origin is None:
        origin = GeodeticReferenceOrigin(39.11, -77.17, base_elevation_m, "King_Farm_Ref")

    half = extent_m / 2.0
    x = np.linspace(-half, half, int(round(extent_m / resolution_m)) + 1)
    y = np.linspace(-half, half, int(round(extent_m / resolution_m)) + 1)
    xx, yy = np.meshgrid(x, y)

    # Centered plateau within +/- 2000 m
    in_plateau = (np.abs(xx) <= 2000.0) & (np.abs(yy) <= 2000.0)
    grid = np.full_like(xx, base_elevation_m, dtype=np.float64)
    grid[in_plateau] += plateau_height_m

    return DigitalElevationModel(
        origin=origin,
        x_min_m=-half,
        x_max_m=half,
        y_min_m=-half,
        y_max_m=half,
        dx_m=resolution_m,
        dy_m=resolution_m,
        elevation_grid_m=grid.astype(np.float64),
        terrain_name="urban_plateau",
    )
