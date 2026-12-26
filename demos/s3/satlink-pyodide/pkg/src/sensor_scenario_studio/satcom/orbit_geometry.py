"""Two-body/J2 satellite orbits, ECI-to-ECEF, ground-site look angles and visibility windows (SATCOM-S1).

Canonical SATCOM geometry home for epic #2327, slice S1 (#2335). Later slices (Doppler and delay, link budget,
interference, NTN channel) build on these positions and look angles.

Model scope (educational, synthetic):
- Keplerian elements at an epoch t = 0, with fail-closed validation.
- Two-body propagation via Kepler's equation (vectorized Newton solver). Optional J2 *secular* drift of the
  RAAN, argument of perigee and mean anomaly (mean elements; no short-period terms, drag or third bodies). The
  returned velocity is the exact time derivative of the returned position in both modes; with J2 it includes
  the element-rate terms (RAAN about the pole, perigee about the orbit normal, extra mean motion).
- Inputs must be finite; NaN or infinite elements, sites, times, masks or controls raise ``ValueError``.
- The inertial frame is a pseudo-inertial, equator-aligned frame. Earth-fixed coordinates use a simple rotation
  theta(t) = theta0 + omega_E * t, with no precession, nutation or polar motion. theta0 is an input, not a date.
- Ground sites use WGS84 geodetic <-> ECEF from ``scenario/terrain_elevation`` (canonical home); topocentric
  East-North-Up uses its ``ecef_delta_to_enu`` rotation. Azimuth is clockwise from north.
- Spherical-Earth reference formulas for slant range and Earth central angle, for checks and quick budgets.

References (public textbooks and standards):
- Vallado, D. A., "Fundamentals of Astrodynamics and Applications", 4th ed. (Kepler's equation, Example 2-1;
  J2 secular rates; site/look-angle geometry).
- Curtis, H. D., "Orbital Mechanics for Engineering Students" (perifocal-to-inertial rotation, vis-viva).
- NIMA TR8350.2, "Department of Defense World Geodetic System 1984" (GM, omega_E, ellipsoid).
- Pratt, T., Allnutt, J., "Satellite Communications" (slant range and coverage angle vs elevation).

Synthetic, unclassified, educational only (IP_BOUNDARY.md): no real satellites, operators or element sets.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from sensor_scenario_studio.scenario.terrain_elevation import (
    WGS84_A_M,
    ecef_delta_to_enu,
    ecef_to_geodetic,
    geodetic_to_ecef,
)

MU_EARTH_M3_S2 = 3.986004418e14  # WGS84 GM, m^3/s^2
OMEGA_EARTH_RAD_S = 7.292115e-5  # WGS84 Earth rotation rate, rad/s
J2_EARTH = 1.08262668e-3  # Second zonal harmonic (EGM96 / WGS84 value)
EARTH_EQUATORIAL_RADIUS_M = WGS84_A_M
_MAX_REFINE_ITER = 200  # bisection / golden-section cap; float resolution is reached well before this
_PEAK_RISE_DEG = 1e-9  # elevation rise that counts as a sampled peak, above floating-point noise
_MAX_VISIBILITY_SAMPLES = 1_000_000  # keeps each (N, 3) state array near 24 MB


def _require_finite(**values: float) -> None:
    for name, value in values.items():
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")


def _finite_times(t_s) -> np.ndarray:
    t = np.atleast_1d(np.asarray(t_s, dtype=np.float64))
    if not np.all(np.isfinite(t)):
        raise ValueError("t_s must be finite")
    return t


def _state_rows(name: str, values) -> np.ndarray:
    """A finite (N, 3) state array; a single 3-vector becomes one row."""
    arr = np.atleast_2d(np.asarray(values, dtype=np.float64))
    if arr.ndim != 2 or arr.shape[1] != 3 or arr.shape[0] == 0:
        raise ValueError(f"{name} must have shape (3,) or (N, 3)")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must be finite")
    return arr


@dataclass(frozen=True)
class KeplerianElements:
    """Classical orbital elements at epoch t = 0 (angles in degrees)."""

    semi_major_axis_m: float
    eccentricity: float
    inclination_deg: float
    raan_deg: float = 0.0
    arg_perigee_deg: float = 0.0
    mean_anomaly_deg: float = 0.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.semi_major_axis_m) or self.semi_major_axis_m <= 0.0:
            raise ValueError("semi_major_axis_m must be positive and finite")
        if not (0.0 <= self.eccentricity < 1.0):
            raise ValueError("eccentricity must be in [0, 1) (closed orbits only)")
        if not (0.0 <= self.inclination_deg <= 180.0):
            raise ValueError("inclination_deg must be in [0, 180]")
        for name in ("raan_deg", "arg_perigee_deg", "mean_anomaly_deg"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"{name} must be finite")
        if self.perigee_radius_m <= EARTH_EQUATORIAL_RADIUS_M:
            raise ValueError("perigee radius must be above the WGS84 equatorial radius")

    @property
    def perigee_radius_m(self) -> float:
        return self.semi_major_axis_m * (1.0 - self.eccentricity)

    @property
    def apogee_radius_m(self) -> float:
        return self.semi_major_axis_m * (1.0 + self.eccentricity)

    @property
    def semi_latus_rectum_m(self) -> float:
        return self.semi_major_axis_m * (1.0 - self.eccentricity**2)

    @property
    def mean_motion_rad_s(self) -> float:
        return math.sqrt(MU_EARTH_M3_S2 / self.semi_major_axis_m**3)

    @property
    def period_s(self) -> float:
        """Two-body period 2 pi sqrt(a^3 / mu)."""
        return 2.0 * math.pi / self.mean_motion_rad_s


def circular_orbit(
    altitude_m: float,
    inclination_deg: float,
    raan_deg: float = 0.0,
    arg_latitude_deg: float = 0.0,
) -> KeplerianElements:
    """Circular orbit at an altitude above the WGS84 equatorial radius; the argument of latitude sits in M."""
    return KeplerianElements(
        semi_major_axis_m=EARTH_EQUATORIAL_RADIUS_M + altitude_m,
        eccentricity=0.0,
        inclination_deg=inclination_deg,
        raan_deg=raan_deg,
        arg_perigee_deg=0.0,
        mean_anomaly_deg=arg_latitude_deg,
    )


def geostationary_radius_m() -> float:
    """Radius whose two-body period equals one sidereal rotation: (mu / omega_E^2)^(1/3)."""
    return (MU_EARTH_M3_S2 / OMEGA_EARTH_RAD_S**2) ** (1.0 / 3.0)


def geostationary_orbit(longitude_deg: float, gmst0_rad: float = 0.0) -> KeplerianElements:
    """Ideal geostationary orbit whose sub-satellite point sits at ``longitude_deg`` (two-body, no J2)."""
    return KeplerianElements(
        semi_major_axis_m=geostationary_radius_m(),
        eccentricity=0.0,
        inclination_deg=0.0,
        mean_anomaly_deg=(longitude_deg + math.degrees(gmst0_rad)) % 360.0,
    )


def solve_kepler(mean_anomaly_rad, eccentricity: float, tol: float = 1e-14, max_iter: int = 50) -> np.ndarray:
    """Solve M = E - e sin E for the eccentric anomaly E (radians), elementwise by Newton's method.

    Invalid inputs raise ``ValueError``; ``RuntimeError`` is reserved for a genuine failure to converge.
    """
    if not (0.0 <= eccentricity < 1.0):
        raise ValueError("eccentricity must be in [0, 1)")
    if not (math.isfinite(tol) and tol > 0.0):
        raise ValueError("tol must be finite and positive")
    if isinstance(max_iter, bool) or not isinstance(max_iter, (int, np.integer)) or max_iter < 1:
        raise ValueError("max_iter must be a positive integer")
    m = np.asarray(mean_anomaly_rad, dtype=np.float64)
    if not np.all(np.isfinite(m)):
        raise ValueError("mean_anomaly_rad must be finite")
    m = np.mod(m, 2.0 * math.pi)
    e_anom = np.where(eccentricity < 0.8, m, math.pi)
    for _ in range(max_iter):
        f = e_anom - eccentricity * np.sin(e_anom) - m
        step = f / (1.0 - eccentricity * np.cos(e_anom))
        e_anom = e_anom - step
        if np.all(np.abs(step) < tol):
            return e_anom
    raise RuntimeError("Kepler solver did not converge")


def j2_secular_rates(elements: KeplerianElements) -> tuple[float, float, float]:
    """Secular J2 rates (rad/s): dRAAN/dt, d(arg perigee)/dt and the extra dM/dt beyond the mean motion."""
    n = elements.mean_motion_rad_s
    e = elements.eccentricity
    cos_i = math.cos(math.radians(elements.inclination_deg))
    k = 1.5 * n * J2_EARTH * (EARTH_EQUATORIAL_RADIUS_M / elements.semi_latus_rectum_m) ** 2
    raan_dot = -k * cos_i
    argp_dot = 0.5 * k * (5.0 * cos_i**2 - 1.0)
    mean_anomaly_dot = 0.5 * k * math.sqrt(1.0 - e**2) * (3.0 * cos_i**2 - 1.0)
    return raan_dot, argp_dot, mean_anomaly_dot


def propagate_eci(
    elements: KeplerianElements,
    t_s,
    include_j2: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Inertial position and velocity, each of shape (N, 3) in metres and m/s, at times ``t_s`` (seconds).

    With ``include_j2`` the elements drift secularly; the velocity is still the exact time derivative of the
    returned position (it includes the element-rate terms), not the osculating two-body velocity.
    """
    t = _finite_times(t_s)
    a = elements.semi_major_axis_m
    e = elements.eccentricity
    n = elements.mean_motion_rad_s
    raan_dot = argp_dot = m_dot = 0.0
    if include_j2:
        raan_dot, argp_dot, m_dot = j2_secular_rates(elements)

    raan = math.radians(elements.raan_deg) + raan_dot * t
    argp = math.radians(elements.arg_perigee_deg) + argp_dot * t
    mean_anom = math.radians(elements.mean_anomaly_deg) + (n + m_dot) * t
    inc = math.radians(elements.inclination_deg)

    ecc_anom = solve_kepler(mean_anom, e)
    cos_e, sin_e = np.cos(ecc_anom), np.sin(ecc_anom)
    root = math.sqrt(1.0 - e**2)
    radius = a * (1.0 - e * cos_e)
    # Perifocal position and velocity.
    xp, yp = a * (cos_e - e), a * root * sin_e
    vfac = math.sqrt(MU_EARTH_M3_S2 * a) / radius
    vxp, vyp = -vfac * sin_e, vfac * root * cos_e

    co, so = np.cos(raan), np.sin(raan)
    cw, sw = np.cos(argp), np.sin(argp)
    ci, si = math.cos(inc), math.sin(inc)
    # Columns P and Q of the perifocal-to-inertial rotation R3(-RAAN) R1(-i) R3(-argp).
    p = np.stack([co * cw - so * sw * ci, so * cw + co * sw * ci, sw * si], axis=-1)
    q = np.stack([-co * sw - so * cw * ci, -so * sw + co * cw * ci, cw * si], axis=-1)
    r = xp[:, None] * p + yp[:, None] * q
    v = vxp[:, None] * p + vyp[:, None] * q
    if include_j2:
        # Exact derivative of the drifting mean-element position: faster in-orbit motion, plus rotation of the
        # orbit about the pole (RAAN rate) and of the perigee about the orbit normal (perigee rate).
        w = np.cross(p, q)
        z_hat = np.array([0.0, 0.0, 1.0])
        v = v * (1.0 + m_dot / n) + raan_dot * np.cross(z_hat, r) + argp_dot * np.cross(w, r)
    return r, v


def eci_to_ecef(
    r_eci: np.ndarray,
    v_eci: np.ndarray,
    t_s,
    gmst0_rad: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Rotate inertial states into Earth-fixed axes with theta = theta0 + omega_E t (simple Earth rotation).

    The Earth-fixed velocity includes the transport term: v_ecef = R v_eci - omega x r_ecef.
    Positions and velocities are matching finite (N, 3) arrays (or single 3-vectors). ``t_s`` is either one
    time applied to every row or one time per row.
    """
    t = _finite_times(t_s)
    _require_finite(gmst0_rad=gmst0_rad)
    r_eci = _state_rows("r_eci", r_eci)
    v_eci = _state_rows("v_eci", v_eci)
    if r_eci.shape != v_eci.shape:
        raise ValueError("r_eci and v_eci must have the same shape")
    if t.size not in (1, r_eci.shape[0]):
        raise ValueError("t_s must be one time or one time per state row")
    theta = gmst0_rad + OMEGA_EARTH_RAD_S * t
    c, s = np.cos(theta), np.sin(theta)
    x = c * r_eci[:, 0] + s * r_eci[:, 1]
    y = -s * r_eci[:, 0] + c * r_eci[:, 1]
    r_ecef = np.stack([x, y, r_eci[:, 2]], axis=-1)
    vx = c * v_eci[:, 0] + s * v_eci[:, 1] + OMEGA_EARTH_RAD_S * y
    vy = -s * v_eci[:, 0] + c * v_eci[:, 1] - OMEGA_EARTH_RAD_S * x
    v_ecef = np.stack([vx, vy, v_eci[:, 2]], axis=-1)
    return r_ecef, v_ecef


@dataclass(frozen=True)
class GroundSite:
    """Fictional ground terminal on the WGS84 ellipsoid."""

    lat_deg: float
    lon_deg: float
    alt_m: float = 0.0

    def __post_init__(self) -> None:
        _require_finite(lat_deg=self.lat_deg, lon_deg=self.lon_deg, alt_m=self.alt_m)
        if not (-90.0 <= self.lat_deg <= 90.0):
            raise ValueError("lat_deg must be in [-90, 90]")

    @property
    def ecef_m(self) -> np.ndarray:
        return np.array(geodetic_to_ecef(self.lat_deg, self.lon_deg, self.alt_m))


@dataclass(frozen=True)
class LookAngles:
    """Topocentric geometry from a ground site (arrays of equal length)."""

    azimuth_deg: np.ndarray  # clockwise from north, [0, 360)
    elevation_deg: np.ndarray
    slant_range_m: np.ndarray
    range_rate_mps: np.ndarray  # positive when receding


def look_angles(site: GroundSite, r_ecef: np.ndarray, v_ecef: np.ndarray | None = None) -> LookAngles:
    """Azimuth, elevation, slant range and range rate of Earth-fixed positions seen from a fixed site.

    Positions (and velocities, when given) are finite (N, 3) arrays of matching shape. A position at the
    site itself has no defined direction and raises ``ValueError``. The range rate is NaN only when
    ``v_ecef`` is omitted.
    """
    r_ecef = _state_rows("r_ecef", r_ecef)
    v = None
    if v_ecef is not None:
        v = _state_rows("v_ecef", v_ecef)
        if v.shape != r_ecef.shape:
            raise ValueError("v_ecef must have the same shape as r_ecef")
    d = r_ecef - site.ecef_m
    e, n, u = ecef_delta_to_enu(d[:, 0], d[:, 1], d[:, 2], site.lat_deg, site.lon_deg)
    rng = np.sqrt(e**2 + n**2 + u**2)
    if np.any(rng <= 0.0):
        raise ValueError("position coincides with the site: look angles are undefined")
    az = np.mod(np.degrees(np.arctan2(e, n)), 360.0)
    el = np.degrees(np.arctan2(u, np.hypot(e, n)))
    if v is None:
        rr = np.full(rng.shape, np.nan)
    else:
        rr = np.einsum("ij,ij->i", d, v) / rng
    return LookAngles(azimuth_deg=az, elevation_deg=el, slant_range_m=rng, range_rate_mps=rr)


def satellite_ecef(
    elements: KeplerianElements,
    t_s,
    include_j2: bool = False,
    gmst0_rad: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Earth-fixed position and velocity of the satellite at times ``t_s``."""
    r, v = propagate_eci(elements, t_s, include_j2)
    return eci_to_ecef(r, v, t_s, gmst0_rad)


def satellite_look_angles(
    elements: KeplerianElements,
    site: GroundSite,
    t_s,
    include_j2: bool = False,
    gmst0_rad: float = 0.0,
) -> LookAngles:
    """Look angles of the satellite from ``site`` at times ``t_s``."""
    r, v = satellite_ecef(elements, t_s, include_j2, gmst0_rad)
    return look_angles(site, r, v)


def sub_satellite_points(r_ecef: np.ndarray) -> np.ndarray:
    """Geodetic (lat_deg, lon_deg, alt_m) rows of the ground track, via the canonical WGS84 conversion."""
    r_ecef = np.atleast_2d(r_ecef)
    return np.array([ecef_to_geodetic(*row) for row in r_ecef])


@dataclass(frozen=True)
class VisibilityWindow:
    """One pass above the elevation mask. ``*_clipped`` marks a window cut by the search interval."""

    aos_s: float
    los_s: float
    max_elevation_deg: float
    time_of_max_elevation_s: float
    aos_clipped: bool = False
    los_clipped: bool = False

    @property
    def duration_s(self) -> float:
        return self.los_s - self.aos_s


def visibility_windows(
    elements: KeplerianElements,
    site: GroundSite,
    t_start_s: float,
    t_end_s: float,
    min_elevation_deg: float = 0.0,
    step_s: float = 10.0,
    include_j2: bool = False,
    gmst0_rad: float = 0.0,
    tol_s: float = 1e-3,
) -> list[VisibilityWindow]:
    """Passes above ``min_elevation_deg`` in [t_start_s, t_end_s].

    Elevation is sampled every ``step_s`` and crossings are refined by bisection to ``tol_s``. Passes shorter
    than ``step_s`` can be missed, so choose a step well below the shortest pass of interest. The maximum
    elevation is found by refining *every* sampled local maximum inside the window by golden-section search
    (plus the clipped endpoints), so a long window with several elevation peaks reports the highest one; peaks
    narrower than ``step_s`` can still be missed. Refinement stops at ``tol_s`` or at floating-point resolution,
    whichever comes first, so a very small ``tol_s`` cannot loop forever.
    """
    _require_finite(
        t_start_s=t_start_s, t_end_s=t_end_s, min_elevation_deg=min_elevation_deg,
        step_s=step_s, tol_s=tol_s, gmst0_rad=gmst0_rad,
    )
    if t_end_s <= t_start_s:
        raise ValueError("t_end_s must be after t_start_s")
    if step_s <= 0.0 or tol_s <= 0.0:
        raise ValueError("step_s and tol_s must be positive")
    if not (-90.0 <= min_elevation_deg <= 90.0):
        raise ValueError("min_elevation_deg must be in [-90, 90]")

    def elevation(t) -> np.ndarray:
        el = satellite_look_angles(elements, site, t, include_j2, gmst0_rad).elevation_deg
        if not np.all(np.isfinite(el)):
            raise ValueError("elevation is not finite for these inputs")
        return el

    def crossing(t_lo: float, t_hi: float) -> float:
        above_lo = float(elevation(t_lo)[0]) > min_elevation_deg
        for _ in range(_MAX_REFINE_ITER):
            mid = 0.5 * (t_lo + t_hi)
            if t_hi - t_lo <= tol_s or not (t_lo < mid < t_hi):
                break  # converged, or at floating-point resolution
            if (float(elevation(mid)[0]) > min_elevation_deg) == above_lo:
                t_lo = mid
            else:
                t_hi = mid
        return 0.5 * (t_lo + t_hi)

    def golden_peak(t_lo: float, t_hi: float) -> tuple[float, float]:
        g = (math.sqrt(5.0) - 1.0) / 2.0
        a, b = t_lo, t_hi
        for _ in range(_MAX_REFINE_ITER):
            if b - a <= tol_s:
                break
            c, d = b - g * (b - a), a + g * (b - a)
            if not (a <= c < d <= b):
                break  # floating-point resolution
            if float(elevation(c)[0]) > float(elevation(d)[0]):
                b = d
            else:
                a = c
        t_pk = 0.5 * (a + b)
        return t_pk, float(elevation(t_pk)[0])

    def best_peak(aos: float, los: float, idx: np.ndarray) -> tuple[float, float]:
        """Highest elevation in [aos, los]: the best sample (ends included), improved by refining each
        interior sampled local maximum. Starting from the sampled argmax keeps a slow rise that never clears
        the peak threshold in one step."""
        ts = np.concatenate([[aos], grid[idx], [los]])
        els = elevation(ts)
        k_best = int(np.argmax(els))
        best_t, best_el = float(ts[k_best]), float(els[k_best])
        for k in range(1, ts.size - 1):
            # A real rise into k (beyond float noise) then no rise after: a plateau such as a geostationary
            # satellite is not refined at every sample. A peak flatter than this is already resolved to ~1e-9 deg.
            if els[k] > els[k - 1] + _PEAK_RISE_DEG and els[k] + _PEAK_RISE_DEG >= els[k + 1]:
                t_pk, el_pk = golden_peak(float(ts[k - 1]), float(ts[k + 1]))
                if el_pk > best_el:
                    best_t, best_el = t_pk, el_pk
        return best_t, best_el

    n_steps = int(math.ceil((t_end_s - t_start_s) / step_s))
    if n_steps + 1 > _MAX_VISIBILITY_SAMPLES:  # the grid includes both ends
        raise ValueError("too many samples: increase step_s or shorten the interval")
    grid = np.minimum(t_start_s + step_s * np.arange(n_steps + 1), t_end_s)
    above = elevation(grid) > min_elevation_deg

    windows: list[VisibilityWindow] = []
    i = 0
    while i < grid.size:
        if not above[i]:
            i += 1
            continue
        start_idx = i
        while i + 1 < grid.size and above[i + 1]:
            i += 1
        end_idx = i
        aos_clipped = start_idx == 0
        los_clipped = end_idx == grid.size - 1
        aos = float(grid[0]) if aos_clipped else crossing(grid[start_idx - 1], grid[start_idx])
        los = float(grid[-1]) if los_clipped else crossing(grid[end_idx], grid[end_idx + 1])
        t_pk, el_pk = best_peak(aos, los, np.arange(start_idx, end_idx + 1))
        windows.append(VisibilityWindow(float(aos), float(los), el_pk, t_pk, aos_clipped, los_clipped))
        i += 1
    return windows


def slant_range_spherical_m(
    altitude_m: float,
    elevation_deg: float,
    earth_radius_m: float = EARTH_EQUATORIAL_RADIUS_M,
) -> float:
    """Spherical-Earth slant range: sqrt((R + h)^2 - R^2 cos^2 el) - R sin el."""
    _require_finite(altitude_m=altitude_m, elevation_deg=elevation_deg, earth_radius_m=earth_radius_m)
    el = math.radians(elevation_deg)
    r_s = earth_radius_m + altitude_m
    return math.sqrt(r_s**2 - (earth_radius_m * math.cos(el)) ** 2) - earth_radius_m * math.sin(el)


def earth_central_angle_deg(
    altitude_m: float,
    elevation_deg: float,
    earth_radius_m: float = EARTH_EQUATORIAL_RADIUS_M,
) -> float:
    """Earth central angle between site and sub-satellite point at a given elevation (spherical Earth)."""
    _require_finite(altitude_m=altitude_m, elevation_deg=elevation_deg, earth_radius_m=earth_radius_m)
    el = math.radians(elevation_deg)
    lam = math.acos(earth_radius_m * math.cos(el) / (earth_radius_m + altitude_m)) - el
    return math.degrees(lam)
