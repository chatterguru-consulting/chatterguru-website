"""The S³ web lanes' satellite downlink lab: one pass (or GEO slot), its Doppler and its link margin.

One bounded function, :func:`downlink_sweep`, that a browser (Pyodide) or a server lane can call with plain
numbers and get a JSON-safe result (epic #2394, WEB-02 lane L1). It follows ``comms/tr38901_web_reference``:
it derives no formulas, it only calls the canonical engines and shapes the answer.

- Orbit, passes, range and Doppler: ``satcom/orbit_geometry`` and ``satcom/doppler_delay``.
- Dish gain, noise, ITU-R losses and margin: ``satcom/link_budget``.

Differs from ``satcom/pass_view``: that builds the Workbench's globe pass with a beam footprint and clear-sky
gas only; this adds the ITU-R rain, cloud and scintillation fade and a dish-size input, with no footprint.

Assumptions, stated in every result: circular two-body orbits, a fixed synthetic climate (no climate maps), a
sea-level station at longitude 0, downlink only, and sky noise that rises with the absorbing part of the fade.

Synthetic, unclassified, educational only (IP_BOUNDARY.md): fictional links and stations, no real satellites.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
import reprlib
from typing import Any

import numpy as np

from sensor_scenario_studio.satcom.doppler_delay import link_kinematics, one_way_delay_s
from sensor_scenario_studio.satcom.link_budget import (
    LinkHop,
    ReceiverStage,
    g_over_t_db_per_k,
    p618_rain_attenuation,
    p618_scintillation_db,
    p618_total_attenuation_at_exceedance_db,
    p676_slant_gas_attenuation_db,
    p840_cloud_attenuation_db,
    parabolic_antenna_gain_dbi,
    rain_height_km,
    sky_noise_temperature_k,
    system_noise_temperature_k,
)
from sensor_scenario_studio.satcom.orbit_geometry import (
    GroundSite,
    circular_orbit,
    geostationary_orbit,
    visibility_windows,
)

RESULT_SCHEMA = "s3-satcom-downlink-v1"
ORBIT_CHOICES = ("circular", "geo")

# name: (default, minimum, maximum). Every host validates against this one table.
PARAMETERS: dict[str, tuple[float, float, float]] = {
    "altitude_km": (550.0, 300.0, 20000.0),
    "inclination_deg": (53.0, 0.0, 98.0),
    "geo_offset_deg": (0.0, -60.0, 60.0),
    "station_lat_deg": (40.0, 0.0, 65.0),
    "min_elevation_deg": (10.0, 5.0, 40.0),
    "frequency_ghz": (20.0, 1.0, 50.0),
    "eirp_dbw": (36.0, 0.0, 70.0),
    "dish_m": (0.6, 0.2, 13.0),
    "receiver_temp_k": (150.0, 20.0, 1000.0),
    "rate_mbps": (100.0, 0.01, 2000.0),
    "required_ebn0_db": (4.0, -2.0, 20.0),
    "rain_mm_h": (42.0, 0.0, 150.0),
    "exceedance_pct": (0.1, 0.001, 5.0),
}

DISH_EFFICIENCY = 0.65
OTHER_LOSSES_DB = 1.5  # pointing, polarization and implementation
PRESSURE_HPA, TEMPERATURE_K, WATER_VAPOUR_G_M3 = 1013.25, 290.0, 7.5
CLOUD_LIQUID_KG_M2, WET_REFRACTIVITY, ZERO_ISOTHERM_KM = 0.45, 42.0, 3.8
SEARCH_S = 86400.0
N_POINTS = 121

ASSUMPTIONS = (
    "Fictional satellite and station; circular two-body orbit; downlink only.",
    "Sea-level station; fixed synthetic climate: 7.5 g/m3 water vapour, 0.45 kg/m2 cloud liquid, "
    "rain height 4.16 km, wet refractivity 42. The climate does not change with latitude.",
    "Dish efficiency 0.65 and 1.5 dB of pointing, polarization and implementation loss.",
    "Rain case: ITU-R P.618-13 fade exceeded for the chosen share of an average year, plus the extra sky "
    "noise from its absorbing part. Clear case: P.676 gas only.",
)


def _r(value: float, ndigits: int = 2) -> float:
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"Non-finite numeric value: {v!r}")
    return round(v, ndigits) + 0.0  # no negative zero


def _short(value: Any) -> str:
    """A bounded repr for error text. Python refuses to print integers beyond 4,300 digits."""
    try:
        return reprlib.repr(value)
    except ValueError:
        return f"an oversized {type(value).__name__}"


def check_parameters(params: Mapping[str, Any]) -> tuple[str, dict[str, float]]:
    """Return ``(orbit, values)`` with defaults filled in; raise ``ValueError`` listing every problem."""
    if not isinstance(params, Mapping):
        raise ValueError(f"parameters must be a mapping of names to values; got {_short(params)}")
    if not all(isinstance(k, str) for k in params):
        raise ValueError("parameter names must be text")
    problems = [f"unknown parameter {_short(k)}" for k in sorted(set(params) - set(PARAMETERS) - {"orbit"})]
    orbit = params.get("orbit", "circular")
    if not isinstance(orbit, str) or orbit not in ORBIT_CHOICES:
        problems.append(f"orbit must be one of {', '.join(ORBIT_CHOICES)}; got {_short(orbit)}")
    values: dict[str, float] = {}
    for name, (default, low, high) in PARAMETERS.items():
        raw = params.get(name, default)
        try:
            value = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else math.nan
        except OverflowError:  # an integer too large for a float
            value = math.inf
        if not math.isfinite(value):
            problems.append(f"{name} must be a finite number; got {_short(raw)}")
        elif not low <= value <= high:
            problems.append(f"{name} must be from {low:g} to {high:g}; got {value:g}")
        else:
            values[name] = value
    if problems:
        raise ValueError("; ".join(problems))
    return orbit, values


def _budget(p: dict[str, float], elevation_deg: float, range_m: float, latitude_deg: float) -> dict[str, dict]:
    """Clear-sky and rain-faded budgets at one geometry, every term from ``satcom/link_budget``."""
    f_hz, el, pct = p["frequency_ghz"] * 1e9, float(elevation_deg), p["exceedance_pct"]
    gas = p676_slant_gas_attenuation_db(f_hz, el, PRESSURE_HPA, TEMPERATURE_K, WATER_VAPOUR_G_M3)
    cloud = p840_cloud_attenuation_db(f_hz, el, CLOUD_LIQUID_KG_M2)
    rain = p618_rain_attenuation(f_hz, el, latitude_deg, p["rain_mm_h"], rain_height_km(ZERO_ISOTHERM_KM),
                                 0.0, pct).attenuation_db
    scint = p618_scintillation_db(f_hz, el, pct, p["dish_m"], DISH_EFFICIENCY, WET_REFRACTIVITY)
    # The fixed climate values stand for the 1 % gas and cloud terms that P.618 asks for below 1 %.
    total = p618_total_attenuation_at_exceedance_db(pct, gas, rain, cloud, scint, gas_1pct_db=gas,
                                                    cloud_1pct_db=cloud)
    gain = parabolic_antenna_gain_dbi(p["dish_m"], f_hz, DISH_EFFICIENCY)
    receiver = [ReceiverStage.amplifier(60.0, p["receiver_temp_k"], "receiver")]
    out = {}
    for case, loss, absorbed, parts in (
        ("clear", gas, gas, (gas, 0.0, 0.0, 0.0)),
        ("rain", total, gas + rain + cloud, (gas, rain, cloud, scint)),
    ):
        t_sys = system_noise_temperature_k(sky_noise_temperature_k(absorbed), receiver)
        hop = LinkHop(
            eirp_dbw=p["eirp_dbw"], frequency_hz=f_hz, distance_m=float(range_m),
            g_over_t_db_per_k=g_over_t_db_per_k(gain, t_sys), noise_bandwidth_hz=p["rate_mbps"] * 1e6,
            bit_rate_bps=p["rate_mbps"] * 1e6, atmospheric_loss_db=loss, other_losses_db=OTHER_LOSSES_DB,
            required_ebn0_db=p["required_ebn0_db"],
        )
        out[case] = {
            "free_space_db": hop.free_space_loss_db, "gas_db": parts[0], "rain_db": parts[1],
            "cloud_db": parts[2], "scintillation_db": parts[3], "atmosphere_total_db": loss,
            "other_losses_db": OTHER_LOSSES_DB, "dish_gain_dbi": gain, "system_temp_k": t_sys,
            "g_over_t_db_k": hop.g_over_t_db_per_k, "cn0_dbhz": hop.cn0_dbhz, "ebn0_db": hop.ebn0_db,
            "margin_db": hop.margin_db,
        }
    return out


def downlink_sweep(params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run the lab. Raises ``ValueError`` in plain words for bad inputs or a satellite that is never in view.

    ``orbit="circular"``: the highest pass in 24 h, sampled from rise to set (``x`` is seconds from rise).
    ``orbit="geo"``: the same slot seen from stations at each latitude (``x`` is latitude); the summary is for
    the chosen station.
    """
    orbit, p = check_parameters({} if params is None else params)
    mask, lat, f_hz = p["min_elevation_deg"], p["station_lat_deg"], p["frequency_ghz"] * 1e9
    passes = duration = None
    if orbit == "geo":
        elements = geostationary_orbit(longitude_deg=p["geo_offset_deg"])

        def view(latitude: float):
            kin = link_kinematics(elements, GroundSite(latitude, 0.0, 0.0), [0.0])
            return float(kin.elevation_deg[0]), float(kin.slant_range_m[0])

        peak_el, peak_range = view(lat)
        if peak_el < mask:
            raise ValueError(f"The geostationary satellite is only {peak_el:.1f} deg above the horizon from this "
                             f"station, below the {mask:g} deg minimum. Move the station or the satellite.")
        rows = [(x, *view(float(x)), 0.0) for x in np.linspace(0.0, 75.0, 76)]
        rows = [row for row in rows if row[1] >= mask]
        x_axis = {"kind": "station_latitude_deg"}
        latitudes = [row[0] for row in rows]
    else:
        site = GroundSite(lat, 0.0, 0.0)
        elements = circular_orbit(p["altitude_km"] * 1e3, p["inclination_deg"])
        windows = visibility_windows(elements, site, 0.0, SEARCH_S, min_elevation_deg=mask)
        if not windows:
            raise ValueError(f"This satellite never rises above {mask:g} deg at latitude {lat:g} deg in 24 hours. "
                             "Raise the orbit's inclination or altitude, or move the station.")
        best = max(windows, key=lambda w: w.max_elevation_deg)
        passes, duration = len(windows), best.los_s - best.aos_s
        kin = link_kinematics(elements, site, np.linspace(best.aos_s, best.los_s, N_POINTS))
        # Rise and set are refined to a millisecond, so an end sample can sit just under the mask.
        rows = [(t - best.aos_s, max(el, mask), rng, dop) for t, el, rng, dop in
                zip(kin.t_s, kin.elevation_deg, kin.slant_range_m, kin.doppler_hz(f_hz))]
        top = max(rows, key=lambda row: row[1])
        peak_el, peak_range = top[1], top[2]
        x_axis = {"kind": "seconds_from_rise"}
        latitudes = [lat] * len(rows)

    budgets = [_budget(p, row[1], row[2], at) for row, at in zip(rows, latitudes)]
    clear = [b["clear"]["margin_db"] for b in budgets]
    rain = [b["rain"]["margin_db"] for b in budgets]
    peak = _budget(p, peak_el, peak_range, lat)
    is_pass = orbit == "circular"
    return {
        "schema": RESULT_SCHEMA,
        "orbit": orbit,
        "inputs": {k: p[k] for k in PARAMETERS},
        "summary": {
            "passes_per_day": passes,
            "pass_duration_s": _r(duration, 1) if is_pass else None,
            "peak_elevation_deg": _r(peak_el),
            "range_at_peak_km": _r(peak_range / 1e3, 1),
            "one_way_delay_ms": _r(one_way_delay_s(peak_range) * 1e3),
            "max_doppler_khz": _r(max(abs(row[3]) for row in rows) / 1e3) if is_pass else None,
            "clear_margin_db": _r(peak["clear"]["margin_db"]),
            "rain_margin_db": _r(peak["rain"]["margin_db"]),
            "pass_closed_clear_pct": _r(100.0 * sum(m >= 0 for m in clear) / len(clear), 1) if is_pass else None,
            "pass_closed_rain_pct": _r(100.0 * sum(m >= 0 for m in rain) / len(rain), 1) if is_pass else None,
        },
        "budget": {case: {k: _r(v) for k, v in terms.items()} for case, terms in peak.items()},
        "x": {**x_axis, "values": [_r(row[0]) for row in rows]},
        "elevation_deg": [_r(row[1]) for row in rows],
        "slant_range_km": [_r(row[2] / 1e3, 1) for row in rows],
        "doppler_khz": [_r(row[3] / 1e3) for row in rows] if is_pass else None,
        "clear_margin_db": [_r(m) for m in clear],
        "rain_margin_db": [_r(m) for m in rain],
        "assumptions": list(ASSUMPTIONS),
    }
