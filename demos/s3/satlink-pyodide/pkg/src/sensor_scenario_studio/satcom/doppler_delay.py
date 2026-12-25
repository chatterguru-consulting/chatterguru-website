"""SATCOM link Doppler, Doppler rate, delay, timing advance and NTN pre-compensation residuals (SATCOM-S2).

Canonical home for satellite-link kinematics in epic #2327, slice S2 (#2339). It builds on the S1 geometry in
``satcom/orbit_geometry.py`` (states, look angles, spherical slant range) and derives nothing twice.

Model scope (educational, synthetic):
- Delay is vacuum propagation only, d / c. Tropospheric and ionospheric excess delay belong to the link-budget
  slice (S3). The transparent round trip covers the service link and the feeder link, both ways; the
  regenerative round trip covers the service link only (TR 38.821 Table 4.2-2 definitions).
- Doppler is first order, f_d = -f * range_rate / c, positive when the satellite approaches. The neglected
  second-order term is of order (v/c)^2, about 6e-10 of the carrier for LEO.
- Doppler rate is -f * range_acceleration / c. For two-body states the range acceleration is analytic, using
  the Earth-fixed acceleration of the satellite (gravity, Coriolis and centrifugal terms). With J2 secular drift
  the position model is not a force model, so the range acceleration is a central difference of the exact range
  rate with a documented step.
- Timing advance is the UE-specific part, 2 d / c for the service link. A common timing advance for the feeder
  link is the network's choice and is not modelled.
- Pre-compensation residuals are the Doppler, delay and timing-advance errors left when a terminal (or the
  satellite, for a beam) compensates for a reference point instead of its true position: a beam centre, a
  GNSS-estimated position, or estimated orbital elements.
- Spherical closed forms reproduce the 3GPP TR 38.821 V16.1.0 reference values with a 6,371 km Earth radius
  (Table 4.2-2 distances, round-trip times and differential delays; Table 6.1.1.1-8 beam residual Doppler).
  The maximum Doppler formula is v * R * cos(el) / (R + h) for an in-plane pass, not v * cos(el): the satellite
  velocity is horizontal at the satellite, not at the terminal.

References (public):
- 3GPP TR 38.821 V16.1.0, "Solutions for NR to support non-terrestrial networks (NTN)", clause 4.2
  (Table 4.2-2) and clause 6.1.1.1 (Table 6.1.1.1-8).
- Vallado, D. A., "Fundamentals of Astrodynamics and Applications", 4th ed. (rotating-frame acceleration).
- Pratt, T., Allnutt, J., "Satellite Communications" (slant range and coverage geometry).

Synthetic, unclassified, educational only (IP_BOUNDARY.md): fictional orbits and sites, no real satellites.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from sensor_scenario_studio.satcom.orbit_geometry import (
    MU_EARTH_M3_S2,
    OMEGA_EARTH_RAD_S,
    GroundSite,
    KeplerianElements,
    earth_central_angle_deg,
    eci_to_ecef,
    look_angles,
    propagate_eci,
    satellite_look_angles,
    slant_range_spherical_m,
)

SPEED_OF_LIGHT_M_S = 299_792_458.0  # exact (SI); TR 38.821 Table 4.2-2 note 4 uses the same value
TR38821_EARTH_RADIUS_M = 6_371_000.0  # mean Earth radius that reproduces the TR 38.821 Table 4.2-2 distances
J2_RANGE_ACCEL_STEP_S = 0.5  # central-difference step for the range acceleration with J2 secular drift

_EARTH_ROTATION_SENSE = {"none": 0.0, "prograde": -1.0, "retrograde": 1.0}


def _require_finite(**values: float) -> None:
    for name, value in values.items():
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")


def _require_positive(**values: float) -> None:
    _require_finite(**values)
    for name, value in values.items():
        if value <= 0.0:
            raise ValueError(f"{name} must be positive")


def _ranges(name: str, values) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must be finite")
    if np.any(arr < 0.0):
        raise ValueError(f"{name} must be non-negative")
    return arr


# --------------------------------------------------------------------------------------------------------------
# Delay and timing advance
# --------------------------------------------------------------------------------------------------------------


def one_way_delay_s(range_m):
    """Vacuum propagation delay d / c (seconds) for slant ranges in metres."""
    return _ranges("range_m", range_m) / SPEED_OF_LIGHT_M_S


def round_trip_delay_s(service_range_m, feeder_range_m=None, payload: str = "transparent"):
    """Round-trip propagation delay as defined in TR 38.821 Table 4.2-2.

    ``transparent``: the signal crosses the service link and the feeder link both ways, 2 (d_s + d_f) / c.
    ``regenerative``: the satellite hosts the base station, so only the service link counts, 2 d_s / c.
    """
    service = _ranges("service_range_m", service_range_m)
    if payload == "transparent":
        if feeder_range_m is None:
            raise ValueError("a transparent payload needs feeder_range_m")
        return 2.0 * (service + _ranges("feeder_range_m", feeder_range_m)) / SPEED_OF_LIGHT_M_S
    if payload == "regenerative":
        if feeder_range_m is not None:
            raise ValueError("a regenerative round trip excludes the feeder link; omit feeder_range_m")
        return 2.0 * service / SPEED_OF_LIGHT_M_S
    raise ValueError("payload must be 'transparent' or 'regenerative'")


def timing_advance_s(service_range_m):
    """UE-specific timing advance 2 d / c for the service link (seconds)."""
    return 2.0 * _ranges("service_range_m", service_range_m) / SPEED_OF_LIGHT_M_S


# --------------------------------------------------------------------------------------------------------------
# Link kinematics from the S1 propagator
# --------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LinkKinematics:
    """Range, range rate and range acceleration of one satellite-to-site link (arrays of equal length)."""

    t_s: np.ndarray
    elevation_deg: np.ndarray
    slant_range_m: np.ndarray
    range_rate_mps: np.ndarray  # positive when receding
    range_accel_mps2: np.ndarray

    @property
    def one_way_delay_s(self) -> np.ndarray:
        return self.slant_range_m / SPEED_OF_LIGHT_M_S

    @property
    def doppler_ppm(self) -> np.ndarray:
        """Doppler as a fraction of the carrier, in parts per million (positive when approaching)."""
        return -self.range_rate_mps / SPEED_OF_LIGHT_M_S * 1e6

    @property
    def doppler_rate_ppm_s(self) -> np.ndarray:
        return -self.range_accel_mps2 / SPEED_OF_LIGHT_M_S * 1e6

    def doppler_hz(self, carrier_hz: float) -> np.ndarray:
        _require_positive(carrier_hz=carrier_hz)
        return -carrier_hz * self.range_rate_mps / SPEED_OF_LIGHT_M_S

    def doppler_rate_hz_s(self, carrier_hz: float) -> np.ndarray:
        _require_positive(carrier_hz=carrier_hz)
        return -carrier_hz * self.range_accel_mps2 / SPEED_OF_LIGHT_M_S


def _cross_z(x: np.ndarray) -> np.ndarray:
    """omega x x for omega = (0, 0, omega_E), row-wise."""
    return OMEGA_EARTH_RAD_S * np.stack([-x[:, 1], x[:, 0], np.zeros(len(x))], axis=-1)


def _two_body_ecef_acceleration(r_eci: np.ndarray, t: np.ndarray, gmst0_rad: float,
                                r_ecef: np.ndarray, v_ecef: np.ndarray) -> np.ndarray:
    """Earth-fixed acceleration: R a_eci - 2 omega x v_ecef - omega x (omega x r_ecef)."""
    a_eci = -MU_EARTH_M3_S2 * r_eci / np.linalg.norm(r_eci, axis=1, keepdims=True) ** 3
    a_rot, _ = eci_to_ecef(a_eci, np.zeros_like(a_eci), t, gmst0_rad)  # rotation only (zero velocity)
    return a_rot - 2.0 * _cross_z(v_ecef) - _cross_z(_cross_z(r_ecef))


def link_kinematics(
    elements: KeplerianElements,
    site: GroundSite,
    t_s,
    include_j2: bool = False,
    gmst0_rad: float = 0.0,
) -> LinkKinematics:
    """Range, range rate and range acceleration of the satellite seen from a fixed site at times ``t_s``.

    Two-body: the range acceleration is analytic, (|v|^2 + d.a - range_rate^2) / range in Earth-fixed axes.
    J2 secular: it is a central difference of the exact range rate with step ``J2_RANGE_ACCEL_STEP_S``.
    """
    t = np.atleast_1d(np.asarray(t_s, dtype=np.float64))
    if t.ndim != 1:
        raise ValueError("t_s must be a scalar or a 1-D array")
    r_eci, v_eci = propagate_eci(elements, t, include_j2)  # validates t
    r_ecef, v_ecef = eci_to_ecef(r_eci, v_eci, t, gmst0_rad)
    look = look_angles(site, r_ecef, v_ecef)
    if include_j2:
        h = J2_RANGE_ACCEL_STEP_S
        plus = satellite_look_angles(elements, site, t + h, True, gmst0_rad).range_rate_mps
        minus = satellite_look_angles(elements, site, t - h, True, gmst0_rad).range_rate_mps
        accel = (plus - minus) / (2.0 * h)
    else:
        a_ecef = _two_body_ecef_acceleration(r_eci, t, gmst0_rad, r_ecef, v_ecef)
        d = r_ecef - site.ecef_m
        rng = look.slant_range_m
        accel = (np.einsum("ij,ij->i", v_ecef, v_ecef) + np.einsum("ij,ij->i", d, a_ecef)
                 - look.range_rate_mps**2) / rng
    return LinkKinematics(
        t_s=t,
        elevation_deg=look.elevation_deg,
        slant_range_m=look.slant_range_m,
        range_rate_mps=look.range_rate_mps,
        range_accel_mps2=accel,
    )


@dataclass(frozen=True)
class PrecompensationResidual:
    """What is left after compensating for a reference link instead of the true one (true minus reference)."""

    doppler_ppm: np.ndarray
    doppler_rate_ppm_s: np.ndarray
    one_way_delay_s: np.ndarray
    timing_advance_error_s: np.ndarray

    def doppler_hz(self, carrier_hz: float) -> np.ndarray:
        _require_positive(carrier_hz=carrier_hz)
        return self.doppler_ppm * 1e-6 * carrier_hz


def precompensation_residual(
    elements: KeplerianElements,
    true_site: GroundSite,
    reference_site: GroundSite,
    t_s,
    reference_elements: KeplerianElements | None = None,
    include_j2: bool = False,
    gmst0_rad: float = 0.0,
) -> PrecompensationResidual:
    """Residual Doppler, Doppler rate, delay and timing-advance error after pre-compensation.

    The compensation is computed for ``reference_site`` (a beam centre or a GNSS-estimated terminal position)
    and, optionally, ``reference_elements`` (an ephemeris estimate); the signal actually travels the true link.
    """
    true_link = link_kinematics(elements, true_site, t_s, include_j2, gmst0_rad)
    ref_elements = elements if reference_elements is None else reference_elements
    ref_link = link_kinematics(ref_elements, reference_site, t_s, include_j2, gmst0_rad)
    d_range = true_link.slant_range_m - ref_link.slant_range_m
    return PrecompensationResidual(
        doppler_ppm=true_link.doppler_ppm - ref_link.doppler_ppm,
        doppler_rate_ppm_s=true_link.doppler_rate_ppm_s - ref_link.doppler_rate_ppm_s,
        one_way_delay_s=d_range / SPEED_OF_LIGHT_M_S,
        timing_advance_error_s=2.0 * d_range / SPEED_OF_LIGHT_M_S,
    )


# --------------------------------------------------------------------------------------------------------------
# Spherical-Earth closed forms (TR 38.821 reference cases)
# --------------------------------------------------------------------------------------------------------------


def _relative_speed_mps(altitude_m: float, earth_radius_m: float, earth_rotation: str) -> float:
    """Circular speed in the Earth-fixed frame for an equatorial orbit (prograde slows, retrograde adds)."""
    if earth_rotation not in _EARTH_ROTATION_SENSE:
        raise ValueError("earth_rotation must be 'none', 'prograde' or 'retrograde'")
    r = earth_radius_m + altitude_m
    return math.sqrt(MU_EARTH_M3_S2 / r) + _EARTH_ROTATION_SENSE[earth_rotation] * OMEGA_EARTH_RAD_S * r


def _check_geometry(altitude_m: float, earth_radius_m: float) -> None:
    _require_positive(altitude_m=altitude_m, earth_radius_m=earth_radius_m)


def _check_elevation(elevation_deg: float) -> None:
    _require_finite(elevation_deg=elevation_deg)
    if not (0.0 <= elevation_deg < 90.0):
        raise ValueError("elevation must be in [0, 90) degrees")


def max_slant_range_m(altitude_m: float, min_elevation_deg: float,
                      earth_radius_m: float = TR38821_EARTH_RADIUS_M) -> float:
    """Satellite-to-terminal distance at the minimum elevation (TR 38.821 Table 4.2-2 row)."""
    _check_geometry(altitude_m, earth_radius_m)
    _check_elevation(min_elevation_deg)
    return slant_range_spherical_m(altitude_m, min_elevation_deg, earth_radius_m)


def max_doppler_ppm(altitude_m: float, min_elevation_deg: float, earth_rotation: str = "none",
                    earth_radius_m: float = TR38821_EARTH_RADIUS_M) -> float:
    """Largest |Doppler| (ppm of the carrier) for an Earth-fixed terminal, at the minimum elevation.

    In-plane pass of a circular orbit: |range rate| = v_rel * R cos(el) / (R + h), largest at the lowest
    elevation. ``earth_rotation`` selects an equatorial orbit's sense relative to the Earth's rotation; it is
    exact for an equatorial orbit and an equatorial terminal, and bounds other geometries.
    """
    _check_geometry(altitude_m, earth_radius_m)
    _check_elevation(min_elevation_deg)
    v = _relative_speed_mps(altitude_m, earth_radius_m, earth_rotation)
    sin_nadir = earth_radius_m * math.cos(math.radians(min_elevation_deg)) / (earth_radius_m + altitude_m)
    return abs(v) * sin_nadir / SPEED_OF_LIGHT_M_S * 1e6


def overhead_doppler_rate_ppm_s(altitude_m: float, earth_rotation: str = "none",
                                earth_radius_m: float = TR38821_EARTH_RADIUS_M) -> float:
    """|Doppler rate| (ppm/s) at the zenith of an overhead pass of a circular orbit: r R n_rel^2 / h."""
    _check_geometry(altitude_m, earth_radius_m)
    r = earth_radius_m + altitude_m
    n_rel = _relative_speed_mps(altitude_m, earth_radius_m, earth_rotation) / r
    return r * earth_radius_m * n_rel**2 / altitude_m / SPEED_OF_LIGHT_M_S * 1e6


def beam_edge_residual_doppler_ppm(altitude_m: float, beam_diameter_m: float, earth_rotation: str = "none",
                                   earth_radius_m: float = TR38821_EARTH_RADIUS_M) -> float:
    """Doppler left at the beam edge when the satellite compensates for the beam centre (ppm).

    TR 38.821 Table 6.1.1.1-8 case: the beam centre at the sub-satellite point (where the residual is largest),
    the edge D/2 along the track. Residual = v_rel * R sin(gamma) / rho, gamma = D / (2R).
    """
    _check_geometry(altitude_m, earth_radius_m)
    _require_positive(beam_diameter_m=beam_diameter_m)
    gamma = beam_diameter_m / (2.0 * earth_radius_m)
    if gamma >= math.pi / 2.0:
        raise ValueError("beam_diameter_m is too large for a nadir beam")
    r = earth_radius_m + altitude_m
    rho = math.sqrt(earth_radius_m**2 + r**2 - 2.0 * earth_radius_m * r * math.cos(gamma))
    v = _relative_speed_mps(altitude_m, earth_radius_m, earth_rotation)
    return abs(v) * earth_radius_m * math.sin(gamma) / rho / SPEED_OF_LIGHT_M_S * 1e6


def max_differential_delay_s(altitude_m: float, beam_diameter_m: float, min_elevation_deg: float,
                             earth_radius_m: float = TR38821_EARTH_RADIUS_M) -> float:
    """One-way delay difference across a beam whose far edge sits at the minimum elevation (seconds).

    The near edge is ``beam_diameter_m`` of ground arc closer to the sub-satellite point (clamped at nadir).
    This reproduces the TR 38.821 Table 4.2-2 maximum differential delay for the stated beam sizes.
    """
    _check_geometry(altitude_m, earth_radius_m)
    _require_positive(beam_diameter_m=beam_diameter_m)
    _check_elevation(min_elevation_deg)
    r = earth_radius_m + altitude_m
    far = slant_range_spherical_m(altitude_m, min_elevation_deg, earth_radius_m)
    lam_far = math.radians(earth_central_angle_deg(altitude_m, min_elevation_deg, earth_radius_m))
    lam_near = max(lam_far - beam_diameter_m / earth_radius_m, 0.0)
    near = math.sqrt(earth_radius_m**2 + r**2 - 2.0 * earth_radius_m * r * math.cos(lam_near))
    return (far - near) / SPEED_OF_LIGHT_M_S
