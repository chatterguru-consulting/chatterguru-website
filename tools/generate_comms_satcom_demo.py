"""Generate the Python-backed civilian S³ RF Comms & SATCOM interactive explorer.

Imports the authoritative models from chatterguru-radar-eccm-sandbox
(eccm_sandbox.satcom.* and eccm_sandbox.comms.*), sweeps representative
synthetic civilian parameters, enforces verifiable full-SHA & clean-tree
provenance, preserves explicit null metadata for inapplicable fields, and
writes:
  - demos/s3/comms-satcom/index.html (zero-CDN standalone page)
  - demos/s3/comms-satcom/manifest.json (reproducible SHA-256 receipt)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _git_provenance(repo: Path, *, allow_dirty: bool = False) -> tuple[str, bool]:
    """Return (full_40_char_sha, tree_clean) or raise RuntimeError."""
    sha = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        text=True,
        stderr=subprocess.PIPE,
    ).strip().lower()
    if not FULL_SHA_RE.match(sha):
        raise RuntimeError(f"Expected 40-char git commit SHA from {repo}, got {sha!r}")

    status = subprocess.check_output(
        ["git", "-C", str(repo), "status", "--porcelain"],
        text=True,
        stderr=subprocess.PIPE,
    ).strip()
    clean = status == ""
    if not clean and not allow_dirty:
        raise RuntimeError(
            f"Source repository {repo} has uncommitted changes; commit/stash first "
            f"or pass --allow-dirty explicitly:\n{status}"
        )
    return sha, clean


def _r(val: float, ndigits: int = 3) -> float:
    """Round a finite real number; never silently coerce NaN/Inf to zero."""
    if isinstance(val, (np.floating, np.integer)):
        val = float(val)
    if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
        raise ValueError(f"Non-finite or non-numeric value cannot be serialized: {val!r}")
    return round(float(val), ndigits)


def compute_payload_sha256(payload: dict) -> str:
    """Compute canonical SHA-256 over payload excluding provenance.payload_sha256."""
    stripped = json.loads(json.dumps(payload))
    prov = stripped.get("provenance")
    if isinstance(prov, dict):
        prov.pop("payload_sha256", None)
    canonical = json.dumps(stripped, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_dataset(radar_repo: Path, *, allow_dirty: bool = False) -> dict:
    commit_sha, tree_clean = _git_provenance(radar_repo, allow_dirty=allow_dirty)

    src = str((radar_repo / "src").resolve())
    if src not in sys.path:
        sys.path.insert(0, src)

    from eccm_sandbox.satcom.orbit_geometry import (
        GroundSite,
        circular_orbit,
        geostationary_orbit,
        satellite_look_angles,
        visibility_windows,
        slant_range_spherical_m,
    )
    from eccm_sandbox.satcom.doppler_delay import (
        link_kinematics,
        one_way_delay_s,
        round_trip_delay_s,
        max_doppler_ppm,
        overhead_doppler_rate_ppm_s,
    )
    from eccm_sandbox.satcom.link_budget import (
        LinkHop,
        EndToEndBudget,
        p618_rain_attenuation,
        p676_slant_gas_attenuation_db,
        p840_cloud_attenuation_db,
        p618_scintillation_db,
        p618_total_attenuation_at_exceedance_db,
        rain_height_km,
    )
    from eccm_sandbox.satcom.interference import (
        EarthStationAntenna,
        downlink_c_over_i,
        SalehTwta,
        output_backoff_db,
    )
    from eccm_sandbox.comms.tr38901_large_scale import (
        path_loss_db,
        los_probability,
        o2i_building_loss_db,
        Tr38901Scenario,
        O2IBuildingModel,
    )
    from eccm_sandbox.comms.tr38901_tdl import (
        tdl_power_delay_profile,
        tdl_tap_gains,
        tdl_frequency_response,
        max_doppler_hz,
        TdlProfile,
    )

    c_mps = 299_792_458.0
    site = GroundSite(lat_deg=32.313, lon_deg=-110.822, alt_m=830.0)

    # ------------------------------------------------------------------
    # 1. Orbit Pass & Doppler Kinematics (SATCOM-S1 / S2)
    # ------------------------------------------------------------------
    orbits_data = {}
    orbit_specs = [
        ("leo_550", "LEO 550 km (53° inc)", 550e3, 53.0, False),
        ("leo_1200", "LEO 1,200 km (87.4° polar)", 1200e3, 87.4, False),
        ("meo_8062", "MEO 8,062 km (55° inc)", 8062e3, 55.0, False),
        ("geo_101w", "GEO 35,786 km (101° W)", 35786e3, 0.0, True),
    ]
    for key, label, alt_m, inc_deg, is_geo in orbit_specs:
        if is_geo:
            orb = geostationary_orbit(longitude_deg=-101.0)
            kin0 = link_kinematics(orb, site, np.array([0.0]))
            el0 = float(kin0.elevation_deg[0])
            rng0 = float(kin0.slant_range_m[0])
            lats = np.linspace(0.0, 72.0, 73)
            lat_list, el_list, rng_km_list, owd_ms_list = [], [], [], []
            for lat in lats:
                s_tmp = GroundSite(lat_deg=float(lat), lon_deg=-110.822, alt_m=0.0)
                la = satellite_look_angles(orb, s_tmp, np.array([0.0]))
                el_v = float(la.elevation_deg[0])
                if el_v >= 2.0:
                    lat_list.append(_r(lat, 1))
                    el_list.append(_r(el_v, 2))
                    rng_km_list.append(_r(float(la.slant_range_m[0]) / 1e3, 1))
                    owd_ms_list.append(_r(one_way_delay_s(float(la.slant_range_m[0])) * 1e3, 2))
            orbits_data[key] = {
                "label": label,
                "is_geo": True,
                "altitude_km": _r(alt_m / 1e3, 1),
                "inclination_deg": 0.0,
                "site_elevation_deg": _r(el0, 2),
                "site_slant_range_km": _r(rng0 / 1e3, 1),
                "one_way_delay_ms": _r(one_way_delay_s(rng0) * 1e3, 2),
                "rtt_transparent_ms": _r(
                    round_trip_delay_s(rng0, feeder_range_m=rng0, payload="transparent") * 1e3, 2
                ),
                "rtt_regenerative_ms": _r(round_trip_delay_s(rng0, payload="regenerative") * 1e3, 2),
                "max_doppler_ppm": 0.0,
                "overhead_rate_ppm_s": 0.0,
                "lat_sweep_deg": lat_list,
                "lat_elevation_deg": el_list,
                "lat_slant_range_km": rng_km_list,
                "lat_one_way_ms": owd_ms_list,
            }
        else:
            orb = circular_orbit(
                altitude_m=alt_m, inclination_deg=inc_deg, raan_deg=0.0, arg_latitude_deg=0.0
            )
            wins = visibility_windows(orb, site, 0.0, 86400.0, min_elevation_deg=10.0)
            best = max(wins, key=lambda w: w.max_elevation_deg)
            t_grid = np.linspace(best.aos_s, best.los_s, 121)
            kin = link_kinematics(orb, site, t_grid)
            t_rel = t_grid - best.aos_s
            doppler_ppm = (-kin.range_rate_mps / c_mps) * 1e6
            doppler_rate_ppm_s = (-kin.range_accel_mps2 / c_mps) * 1e6
            min_rng = float(np.min(kin.slant_range_m))
            max_rng = float(np.max(kin.slant_range_m))
            orbits_data[key] = {
                "label": label,
                "is_geo": False,
                "altitude_km": _r(alt_m / 1e3, 1),
                "inclination_deg": inc_deg,
                "pass_duration_s": _r(best.los_s - best.aos_s, 1),
                "max_elevation_deg": _r(best.max_elevation_deg, 2),
                "passes_per_day": len(wins),
                "min_slant_range_km": _r(min_rng / 1e3, 1),
                "max_slant_range_km": _r(max_rng / 1e3, 1),
                "one_way_delay_min_ms": _r(one_way_delay_s(min_rng) * 1e3, 2),
                "one_way_delay_max_ms": _r(one_way_delay_s(max_rng) * 1e3, 2),
                "rtt_transparent_min_ms": _r(
                    round_trip_delay_s(min_rng, feeder_range_m=min_rng, payload="transparent") * 1e3,
                    2,
                ),
                "rtt_regenerative_min_ms": _r(
                    round_trip_delay_s(min_rng, payload="regenerative") * 1e3, 2
                ),
                "max_doppler_ppm": _r(max_doppler_ppm(alt_m, 10.0), 3),
                "overhead_rate_ppm_s": _r(overhead_doppler_rate_ppm_s(alt_m), 4),
                "t_rel_s": [_r(x, 1) for x in t_rel],
                "elevation_deg": [_r(x, 2) for x in kin.elevation_deg],
                "slant_range_km": [_r(x / 1e3, 2) for x in kin.slant_range_m],
                "doppler_ppm": [_r(x, 3) for x in doppler_ppm],
                "doppler_rate_ppm_s": [_r(x, 4) for x in doppler_rate_ppm_s],
            }

    # ------------------------------------------------------------------
    # 2. Atmospheric Attenuation & End-to-End Link Budget (SATCOM-S3)
    # ------------------------------------------------------------------
    elev_grid = [5, 7, 10, 15, 20, 25, 30, 40, 50, 60, 75, 90]
    climates = {
        "arid_sw": {
            "label": "Arid Southwest (32.3° N, 830 m)",
            "lat_deg": 32.313,
            "station_km": 0.83,
            "r001_mm_h": 22.0,
            "h0_km": 4.2,
            "l_red": 0.25,
            "n_wet": 32.0,
            "pressure_hpa": 920.0,
            "temp_k": 295.15,
            "rho_v": 5.0,
        },
        "temperate_ma": {
            "label": "Temperate Mid-Atlantic (39.1° N, 150 m)",
            "lat_deg": 39.12,
            "station_km": 0.15,
            "r001_mm_h": 48.0,
            "h0_km": 3.6,
            "l_red": 0.65,
            "n_wet": 48.0,
            "pressure_hpa": 1005.0,
            "temp_k": 288.15,
            "rho_v": 8.5,
        },
    }
    bands_lb = {
        "s_2p2": {
            "label": "S-band (2.2 GHz DL / 2.0 GHz UL)",
            "f_dl_hz": 2.2e9,
            "f_ul_hz": 2.0e9,
            "ul_eirp_dbw": 46.0,
            "ul_gt": -2.0,
            "dl_eirp_dbw": 36.0,
            "dl_gt": 10.0,
            "bw_hz": 10e6,
            "rate_bps": 10e6,
            "req_ebn0_db": 5.5,
            "dish_m": 2.4,
            "orbit_alt_m": 1200e3,
        },
        "ku_12": {
            "label": "Ku-band (12 GHz DL / 14 GHz UL)",
            "f_dl_hz": 12.0e9,
            "f_ul_hz": 14.0e9,
            "ul_eirp_dbw": 68.0,
            "ul_gt": 4.0,
            "dl_eirp_dbw": 54.0,
            "dl_gt": 22.0,
            "bw_hz": 36e6,
            "rate_bps": 45e6,
            "req_ebn0_db": 6.0,
            "dish_m": 1.8,
            "orbit_alt_m": 35786e3,
        },
        "ka_20": {
            "label": "Ka-band (20 GHz DL / 30 GHz UL)",
            "f_dl_hz": 20.0e9,
            "f_ul_hz": 30.0e9,
            "ul_eirp_dbw": 76.0,
            "ul_gt": 10.0,
            "dl_eirp_dbw": 60.0,
            "dl_gt": 26.0,
            "bw_hz": 50e6,
            "rate_bps": 60e6,
            "req_ebn0_db": 6.5,
            "dish_m": 1.2,
            "orbit_alt_m": 35786e3,
        },
        "q_40": {
            "label": "Q-band (40 GHz DL / 48 GHz UL)",
            "f_dl_hz": 40.0e9,
            "f_ul_hz": 48.0e9,
            "ul_eirp_dbw": 84.0,
            "ul_gt": 15.0,
            "dl_eirp_dbw": 68.0,
            "dl_gt": 31.0,
            "bw_hz": 100e6,
            "rate_bps": 120e6,
            "req_ebn0_db": 7.0,
            "dish_m": 1.2,
            "orbit_alt_m": 35786e3,
        },
    }
    exceedances = [
        ("1.0", 1.0, "1% exceedance (99% avail.)"),
        ("0.1", 0.1, "0.1% exceedance (99.9% avail.)"),
        ("0.01", 0.01, "0.01% exceedance (99.99% avail.)"),
    ]
    link_budget_data = {
        "elev_deg": elev_grid,
        "climates": {k: {"label": v["label"], "r001_mm_h": v["r001_mm_h"]} for k, v in climates.items()},
        "bands": {
            k: {
                "label": v["label"],
                "f_dl_ghz": _r(v["f_dl_hz"] / 1e9, 2),
                "f_ul_ghz": _r(v["f_ul_hz"] / 1e9, 2),
                "orbit_alt_km": _r(v["orbit_alt_m"] / 1e3, 0),
                "rate_mbps": _r(v["rate_bps"] / 1e6, 1),
                "req_ebn0_db": v["req_ebn0_db"],
            }
            for k, v in bands_lb.items()
        },
        "exceedances": [{"key": k, "pct": p, "label": lbl} for k, p, lbl in exceedances],
        "sweeps": {},
    }

    for ck, clim in climates.items():
        hr_km = rain_height_km(clim["h0_km"])
        for bk, b in bands_lb.items():
            for ek, pct, _ in exceedances:
                gas_arr, rain_arr, cloud_arr, scint_arr, tot_arr = [], [], [], [], []
                m_trans_arr, m_regen_arr, cn0_trans_arr, ebn0_trans_arr = [], [], [], []
                for el in elev_grid:
                    gas_dl = p676_slant_gas_attenuation_db(
                        b["f_dl_hz"], float(el), clim["pressure_hpa"], clim["temp_k"], clim["rho_v"]
                    )
                    cloud_dl = p840_cloud_attenuation_db(b["f_dl_hz"], float(el), clim["l_red"])
                    rain_dl_obj = p618_rain_attenuation(
                        b["f_dl_hz"], float(el), clim["lat_deg"], clim["r001_mm_h"], hr_km, clim["station_km"], pct
                    )
                    scint_dl = p618_scintillation_db(
                        b["f_dl_hz"], float(el), pct, b["dish_m"], 0.65, clim["n_wet"]
                    )
                    tot_dl = p618_total_attenuation_at_exceedance_db(
                        pct,
                        gas_dl,
                        rain_dl_obj.attenuation_db,
                        cloud_dl,
                        scint_dl,
                        gas_1pct_db=gas_dl,
                        cloud_1pct_db=cloud_dl,
                    )

                    gas_ul = p676_slant_gas_attenuation_db(
                        b["f_ul_hz"], float(el), clim["pressure_hpa"], clim["temp_k"], clim["rho_v"]
                    )
                    cloud_ul = p840_cloud_attenuation_db(b["f_ul_hz"], float(el), clim["l_red"])
                    rain_ul_obj = p618_rain_attenuation(
                        b["f_ul_hz"], float(el), clim["lat_deg"], clim["r001_mm_h"], hr_km, clim["station_km"], pct
                    )
                    scint_ul = p618_scintillation_db(
                        b["f_ul_hz"], float(el), pct, b["dish_m"], 0.65, clim["n_wet"]
                    )
                    tot_ul = p618_total_attenuation_at_exceedance_db(
                        pct,
                        gas_ul,
                        rain_ul_obj.attenuation_db,
                        cloud_ul,
                        scint_ul,
                        gas_1pct_db=gas_ul,
                        cloud_1pct_db=cloud_ul,
                    )

                    dist_m = slant_range_spherical_m(b["orbit_alt_m"], float(el))
                    ul_hop = LinkHop(
                        eirp_dbw=b["ul_eirp_dbw"],
                        frequency_hz=b["f_ul_hz"],
                        distance_m=dist_m,
                        g_over_t_db_per_k=b["ul_gt"],
                        noise_bandwidth_hz=b["bw_hz"],
                        bit_rate_bps=b["rate_bps"],
                        atmospheric_loss_db=tot_ul,
                        other_losses_db=1.5,
                        required_ebn0_db=b["req_ebn0_db"],
                    )
                    dl_hop = LinkHop(
                        eirp_dbw=b["dl_eirp_dbw"],
                        frequency_hz=b["f_dl_hz"],
                        distance_m=dist_m,
                        g_over_t_db_per_k=b["dl_gt"],
                        noise_bandwidth_hz=b["bw_hz"],
                        bit_rate_bps=b["rate_bps"],
                        atmospheric_loss_db=tot_dl,
                        other_losses_db=1.5,
                        required_ebn0_db=b["req_ebn0_db"],
                    )
                    e2e_t = EndToEndBudget(
                        uplink=ul_hop, downlink=dl_hop, payload="transparent", required_ebn0_db=b["req_ebn0_db"]
                    )
                    e2e_r = EndToEndBudget(uplink=ul_hop, downlink=dl_hop, payload="regenerative")

                    gas_arr.append(_r(gas_dl, 2))
                    rain_arr.append(_r(rain_dl_obj.attenuation_db, 2))
                    cloud_arr.append(_r(cloud_dl, 2))
                    scint_arr.append(_r(scint_dl, 2))
                    tot_arr.append(_r(tot_dl, 2))
                    m_trans_arr.append(_r(e2e_t.margin_db, 2))
                    m_regen_arr.append(_r(e2e_r.margin_db, 2))
                    cn0_trans_arr.append(_r(e2e_t.cn0_dbhz, 2))
                    ebn0_trans_arr.append(_r(e2e_t.ebn0_db, 2))

                link_budget_data["sweeps"][f"{ck}|{bk}|{ek}"] = {
                    "gas_db": gas_arr,
                    "rain_db": rain_arr,
                    "cloud_db": cloud_arr,
                    "scint_db": scint_arr,
                    "total_db": tot_arr,
                    "margin_transparent_db": m_trans_arr,
                    "margin_regenerative_db": m_regen_arr,
                    "cn0_transparent_dbhz": cn0_trans_arr,
                    "ebn0_transparent_db": ebn0_trans_arr,
                }

    # ------------------------------------------------------------------
    # 3. Civilian GSO Adjacent-Satellite Coordination & TWTA Backoff
    # ------------------------------------------------------------------
    off_axis_angles = [round(0.5 * i, 2) for i in range(3, 61)]  # 1.5 to 30.0 deg
    slot_seps = [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0]
    asi_configs = {}
    for mask_name in ("S.580", "S.465"):
        for diam_m in (1.8, 2.4, 3.7):
            for freq_ghz in (12.0, 20.0):
                freq_hz = freq_ghz * 1e9
                d_over_lam = diam_m / (c_mps / freq_hz)
                ant = EarthStationAntenna(site=site, diameter_m=diam_m, efficiency=0.65, mask=mask_name)
                gain_env = [_r(ant.gain_dbi(ang, freq_hz), 2) for ang in off_axis_angles]
                ci_list = []
                topo_angles = []
                for sep in slot_seps:
                    res = downlink_c_over_i(
                        victim_station=ant,
                        wanted_eirp_dbw=55.0,
                        adjacent_eirp_dbw=55.0,
                        victim_slot_deg=-101.0,
                        adjacent_slot_deg=-101.0 + sep,
                        frequency_hz=freq_hz,
                    )
                    ci_list.append(_r(res.c_over_i_db, 2))
                    topo_angles.append(_r(res.off_axis_deg, 2))
                asi_configs[f"{mask_name}|{diam_m}|{int(freq_ghz)}"] = {
                    "on_axis_gain_dbi": _r(ant.gain_dbi(0.0, freq_hz), 2),
                    "d_over_lambda": _r(d_over_lam, 1),
                    "off_axis_gain_dbi": gain_env,
                    "c_over_i_db": ci_list,
                    "topo_off_axis_deg": topo_angles,
                }

    # Civilian Saleh TWTA Input-Backoff vs. Output-Backoff operating curve
    twta_std = SalehTwta()
    ibo_grid = [round(0.5 * i, 1) for i in range(0, 31)]  # 0.0 to 15.0 dB IBO
    obo_curve = [_r(output_backoff_db(twta_std, ibo), 3) for ibo in ibo_grid]
    # Output power relative to saturation = -OBO (dB), linear reference = -IBO (dB)
    pout_rel_sat_db = [_r(-obo, 3) for obo in obo_curve]
    linear_ref_db = [_r(-ibo, 3) for ibo in ibo_grid]
    gain_compression_db = [_r(ibo - obo, 3) for ibo, obo in zip(ibo_grid, obo_curve)]

    coordination_data = {
        "off_axis_deg": off_axis_angles,
        "slot_sep_deg": slot_seps,
        "asi": asi_configs,
        "twta_backoff": {
            "model": "Saleh TWTA (alpha_a=2.1587, beta_a=1.1517)",
            "ibo_db": ibo_grid,
            "obo_db": obo_curve,
            "pout_rel_sat_db": pout_rel_sat_db,
            "linear_ref_db": linear_ref_db,
            "compression_vs_linear_db": gain_compression_db,
        },
    }

    # ------------------------------------------------------------------
    # 4. 3GPP TR 38.901 Path Loss, O2I & TDL Fading (COMMS-C1 / C2)
    # ------------------------------------------------------------------
    tr_scenarios = [
        ("rma", Tr38901Scenario.RMA, "RMa · Rural Macro (35 m BS)", 10.0, 5000.0),
        ("uma", Tr38901Scenario.UMA, "UMa · Urban Macro (25 m BS)", 10.0, 5000.0),
        ("umi", Tr38901Scenario.UMI_STREET_CANYON, "UMi · Street Canyon (10 m BS)", 10.0, 2000.0),
        ("inh", Tr38901Scenario.INH_OFFICE, "InH · Indoor Office (3 m BS)", 2.0, 148.0),
    ]
    tr_freqs = [
        ("0.7", 0.7e9, "700 MHz (Sub-1 GHz)"),
        ("3.5", 3.5e9, "3.5 GHz (5G n78)"),
        ("28", 28.0e9, "28 GHz (mmWave n257)"),
    ]
    tr_data = {
        "scenarios": {k: {"label": lbl, "d_min_m": dmin, "d_max_m": dmax} for k, _, lbl, dmin, dmax in tr_scenarios},
        "freqs": {k: {"label": lbl, "fc_ghz": float(k)} for k, _, lbl in tr_freqs},
        "curves": {},
        "o2i": {},
    }
    for fk, fc_hz, _ in tr_freqs:
        lo_loss, lo_sf = o2i_building_loss_db(O2IBuildingModel.LOW_LOSS, fc_hz, 10.0)
        hi_loss, hi_sf = o2i_building_loss_db(O2IBuildingModel.HIGH_LOSS, fc_hz, 10.0)
        tr_data["o2i"][fk] = {
            "none": {"loss_db": 0.0, "sf_std_db": 0.0},
            "low_loss": {"loss_db": _r(lo_loss, 2), "sf_std_db": _r(lo_sf, 2)},
            "high_loss": {"loss_db": _r(hi_loss, 2), "sf_std_db": _r(hi_sf, 2)},
        }
    for sk, scen_enum, _, dmin, dmax in tr_scenarios:
        dists = np.geomspace(dmin, dmax, 60)
        los_p = [_r(los_probability(scen_enum, float(d)), 4) for d in dists]
        for fk, fc_hz, _ in tr_freqs:
            pl_los, pl_nlos = [], []
            bp_m = None
            sf_los, sf_nlos = 0.0, 0.0
            for d in dists:
                r_los = path_loss_db(scen_enum, fc_hz, float(d), los=True)
                r_nlos = path_loss_db(scen_enum, fc_hz, float(d), los=False)
                pl_los.append(_r(r_los.path_loss_db, 2))
                pl_nlos.append(_r(r_nlos.path_loss_db, 2))
                bp_m = r_los.breakpoint_distance_m
                sf_los = r_los.shadow_fading_std_db
                sf_nlos = r_nlos.shadow_fading_std_db
            tr_data["curves"][f"{sk}|{fk}"] = {
                "d2d_m": [_r(float(d), 2) for d in dists],
                "pl_los_db": pl_los,
                "pl_nlos_db": pl_nlos,
                "p_los": los_p,
                "breakpoint_m": _r(bp_m, 1) if (bp_m is not None and math.isfinite(bp_m)) else None,
                "sf_los_db": _r(sf_los, 2),
                "sf_nlos_db": _r(sf_nlos, 2),
            }

    # TDL Profiles (TDL-A..E) across 30 ns, 100 ns, 300 ns
    tdl_profiles = [
        ("TDL-A", TdlProfile.TDL_A, "TDL-A (NLOS)"),
        ("TDL-B", TdlProfile.TDL_B, "TDL-B (NLOS)"),
        ("TDL-C", TdlProfile.TDL_C, "TDL-C (NLOS)"),
        ("TDL-D", TdlProfile.TDL_D, "TDL-D (LOS · Rician)"),
        ("TDL-E", TdlProfile.TDL_E, "TDL-E (LOS · Strong Rician)"),
    ]
    ds_ns_list = [30, 100, 300]
    freq_offsets_mhz = np.linspace(-20.0, 20.0, 161)
    freq_offsets_hz = freq_offsets_mhz * 1e6
    tdl_data = {
        "profiles": {k: lbl for k, _, lbl in tdl_profiles},
        "ds_ns": ds_ns_list,
        "freq_mhz": [_r(float(f), 2) for f in freq_offsets_mhz],
        "cases": {},
    }
    for idx_p, (pk, penum, _) in enumerate(tdl_profiles):
        for ds_ns in ds_ns_list:
            pdp = tdl_power_delay_profile(penum, ds_ns * 1e-9)
            rng = np.random.default_rng(202600 + idx_p * 1000 + ds_ns)
            fd_hz = max_doppler_hz(15.0, 3.5e9)
            gains = tdl_tap_gains(rng, pdp, fd_hz, np.array([0.0]), n_realizations=3)
            h_mat = tdl_frequency_response(pdp, gains, freq_offsets_hz)
            h_2d = np.reshape(h_mat, (3, len(freq_offsets_hz)))
            h_db = [
                [_r(20.0 * math.log10(max(abs(val), 1e-6)), 2) for val in h_2d[r_i]]
                for r_i in range(3)
            ]
            tap_db = [_r(10.0 * math.log10(max(float(p), 1e-12)), 2) for p in pdp.mean_powers]
            is_rician = any(float(k) > 0.0 for k in pdp.k_factors)
            k_factor_db = (
                _r(pdp.model_k_factor_db, 2)
                if is_rician and pdp.model_k_factor_db is not None and math.isfinite(pdp.model_k_factor_db)
                else None
            )
            tdl_data["cases"][f"{pk}|{ds_ns}"] = {
                "n_taps": int(pdp.n_taps),
                "fading_type": "rician_los" if is_rician else "rayleigh_nlos",
                "rms_ds_ns": _r(pdp.rms_delay_spread_s * 1e9, 2),
                "mean_delay_ns": _r(pdp.mean_delay_s * 1e9, 2),
                "k_factor_db": k_factor_db,
                "delays_ns": [_r(float(d) * 1e9, 2) for d in pdp.delays_s],
                "powers_db": tap_db,
                "h_mag_db": h_db,
            }

    payload = {
        "provenance": {
            "schema": "s3-comms-satcom-export-v2",
            "source_repo": "chatterguru-radar-eccm-sandbox",
            "source_commit": commit_sha,
            "source_tree_clean": tree_clean,
            "modules": [
                "satcom.orbit_geometry",
                "satcom.doppler_delay",
                "satcom.link_budget",
                "satcom.interference",
                "comms.tr38901_large_scale",
                "comms.tr38901_tdl",
            ],
            "reference_site": {
                "name": "Southwestern US synthetic ground terminal",
                "lat_deg": 32.313,
                "lon_deg": -110.822,
                "alt_m": 830.0,
            },
            "scope": "Civilian educational RF propagation and SATCOM engineering sweeps",
            "classification": "Unclassified · Synthetic generic civilian RF/SATCOM parameters",
        },
        "orbits": orbits_data,
        "link_budget": link_budget_data,
        "coordination": coordination_data,
        "tr38901": tr_data,
        "tdl": tdl_data,
    }
    payload["provenance"]["payload_sha256"] = compute_payload_sha256(payload)
    return payload


HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RF Comms &amp; SATCOM Channel Explorer | Chatterguru S³ Studio</title>
<meta name="description" content="Civilian educational S³ Workbench export for SATCOM orbit kinematics, ITU-R P.618/P.676/P.840 link budgets, ITU-R S.580/S.465 GSO coordination, Saleh TWTA backoff, and 3GPP TR 38.901 propagation and TDL fading.">
<style>
:root {
  --bg: #0b1420;
  --panel: #101d2e;
  --card: #142438;
  --line: #274059;
  --text: #e8f0f6;
  --muted: #9ab0c4;
  --accent: #7fd3cf;
  --accent-2: #f2c14e;
  --danger: #f07167;
  --ok: #58d68d;
  --purple: #b39ddb;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  min-height: 100%;
  background: var(--bg);
  color: var(--text);
  font: 14px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
  overflow-x: hidden;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
header.topbar {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
  padding: 10px 16px;
  background: rgba(11, 20, 32, 0.95);
  border-bottom: 1px solid var(--line);
  backdrop-filter: blur(8px);
}
header.topbar h1 {
  font-size: 16px;
  margin: 0;
  flex: 1;
  min-width: 180px;
}
header.topbar .links {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  font-size: 13px;
}
.badge {
  display: inline-block;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(127, 211, 207, 0.14);
  color: var(--accent);
  border: 1px solid rgba(127, 211, 207, 0.35);
}
main {
  max-width: 1280px;
  margin: 0 auto;
  padding: 16px;
}
.intro {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 10px 20px;
  align-items: center;
  padding: 12px 14px;
  margin-bottom: 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  font-size: 13px;
  color: var(--muted);
}
.intro strong { color: var(--text); }
.intro code { word-break: break-all; }
.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.tab-btn {
  font: inherit;
  font-weight: 600;
  color: var(--text);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 9px 14px;
  cursor: pointer;
  min-height: 40px;
}
.tab-btn:hover { border-color: var(--accent); }
.tab-btn[aria-selected="true"] {
  background: var(--accent);
  color: #062026;
  border-color: var(--accent);
}
.tab-btn:focus-visible, select:focus-visible {
  outline: 2px solid var(--accent-2);
  outline-offset: 2px;
}
.tab-panel[hidden] { display: none; }
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  margin-bottom: 14px;
}
.control {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 180px;
  flex: 1;
}
.control label {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
}
.control select {
  font: inherit;
  color: var(--text);
  background: #172b42;
  border: 1px solid #355473;
  border-radius: 6px;
  padding: 7px 10px;
  min-height: 36px;
  max-width: 100%;
}
.kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.kpi {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 12px;
  min-width: 0;
}
.kpi .k { font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
.kpi .v { font-size: 19px; font-weight: 700; font-variant-numeric: tabular-nums; margin-top: 2px; }
.kpi .s { font-size: 12px; color: var(--muted); }
.charts-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 14px;
}
.chart-card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.chart-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.chart-head h2 {
  font-size: 14px;
  margin: 0;
}
.chart-head .sub {
  font-size: 12px;
  color: var(--muted);
}
.legend-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: var(--muted);
}
.legend-item { display: inline-flex; align-items: center; gap: 6px; }
.swatch { width: 12px; height: 3px; border-radius: 2px; display: inline-block; }
.canvas-wrap {
  position: relative;
  width: 100%;
  height: 290px;
}
.canvas-wrap canvas {
  width: 100%;
  height: 100%;
  display: block;
  border-radius: 6px;
  background: #09111b;
}
.hover-readout {
  min-height: 20px;
  font-size: 12px;
  color: var(--accent);
  font-variant-numeric: tabular-nums;
  word-break: break-word;
}
body.embed-mode header.topbar { display: none; }
body.embed-mode main { padding-top: 10px; }
footer.prov {
  margin-top: 18px;
  padding: 12px 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  font-size: 12px;
  color: var(--muted);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px 18px;
}
footer.prov code { color: var(--text); font-size: 11.5px; word-break: break-all; }
@media (max-width: 640px) {
  main { padding: 10px; }
  .control { min-width: 100%; }
  .charts-grid { grid-template-columns: 1fr; }
  .canvas-wrap { height: 230px; }
}
</style>
</head>
<body>
<header class="topbar">
  <a href="../../../s3-studio.html">← Chatterguru S³ Studio</a>
  <h1>RF Comms &amp; SATCOM Channel Explorer</h1>
  <div class="links">
    <span class="badge">Precomputed Python sweeps</span>
    <a href="../../../s3-comms-satcom-guide.html">Model guide &amp; equations</a>
    <a href="manifest.json">Manifest &amp; SHA-256</a>
  </div>
</header>

<main>
  <section class="intro">
    <div>
      <strong>Civilian educational precomputed sweeps:</strong> every curve below was exported from the S³ Workbench’s
      <code>satcom/*</code> (ITU-R P.618/P.676/P.840, S.580/S.465, Saleh TWTA backoff) and <code>comms/*</code> (3GPP TR 38.901 &amp; TDL-A–E) Python engines using generic, synthetic, unclassified parameters. This browser page explores precomputed curves rather than executing live Python simulations.
    </div>
    <div id="prov-short"></div>
  </section>

  <div class="tabs" role="tablist" aria-label="RF Comms and SATCOM analyses">
    <button class="tab-btn" role="tab" id="tab-orbit" aria-selected="true" aria-controls="panel-orbit">1. Orbit Pass &amp; Doppler</button>
    <button class="tab-btn" role="tab" id="tab-link" aria-selected="false" aria-controls="panel-link">2. ITU-R Link Budget</button>
    <button class="tab-btn" role="tab" id="tab-coord" aria-selected="false" aria-controls="panel-coord">3. GSO Coordination &amp; TWTA</button>
    <button class="tab-btn" role="tab" id="tab-3gpp" aria-selected="false" aria-controls="panel-3gpp">4. 3GPP TR 38.901 &amp; TDL</button>
  </div>

  <!-- TAB 1: ORBIT & DOPPLER -->
  <section class="tab-panel" id="panel-orbit" role="tabpanel" aria-labelledby="tab-orbit">
    <div class="controls">
      <div class="control">
        <label for="sel-orbit">Orbit Regime (32.3° N Reference Terminal)</label>
        <select id="sel-orbit">
          <option value="leo_550">LEO 550 km (53° inc)</option>
          <option value="leo_1200">LEO 1,200 km (87.4° polar)</option>
          <option value="meo_8062">MEO 8,062 km (55° inc)</option>
          <option value="geo_101w">GEO 35,786 km (101° W)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-orbit-band">Carrier Frequency (for Doppler scaling)</label>
        <select id="sel-orbit-band">
          <option value="2.2">S-band · 2.2 GHz</option>
          <option value="12.0">Ku-band · 12.0 GHz</option>
          <option value="20.0" selected>Ka-band · 20.0 GHz</option>
        </select>
      </div>
    </div>
    <div class="kpis" id="kpis-orbit"></div>
    <div class="charts-grid">
      <article class="chart-card">
        <div class="chart-head">
          <h2 id="orbit-c1-title">Pass Elevation &amp; Slant Range</h2>
          <span class="sub" id="orbit-c1-sub">Highest 24 h pass above 10° mask</span>
        </div>
        <div class="legend-row" id="orbit-c1-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-orbit-1"></canvas></div>
        <div class="hover-readout" id="ro-orbit-1">Move cursor across chart to inspect values.</div>
      </article>
      <article class="chart-card">
        <div class="chart-head">
          <h2 id="orbit-c2-title">Doppler Shift &amp; Rate</h2>
          <span class="sub" id="orbit-c2-sub">Carrier frequency shift along pass</span>
        </div>
        <div class="legend-row" id="orbit-c2-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-orbit-2"></canvas></div>
        <div class="hover-readout" id="ro-orbit-2">Move cursor across chart to inspect values.</div>
      </article>
    </div>
  </section>

  <!-- TAB 2: LINK BUDGET -->
  <section class="tab-panel" id="panel-link" role="tabpanel" aria-labelledby="tab-link" hidden>
    <div class="controls">
      <div class="control">
        <label for="sel-lb-climate">Ground Climate &amp; Elevation</label>
        <select id="sel-lb-climate">
          <option value="arid_sw">Arid Southwest (32.3° N, R0.01 = 22 mm/h)</option>
          <option value="temperate_ma">Temperate Mid-Atlantic (39.1° N, R0.01 = 48 mm/h)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-lb-band">Frequency Band</label>
        <select id="sel-lb-band">
          <option value="s_2p2">S-band (2.2 / 2.0 GHz · LEO 1,200 km)</option>
          <option value="ku_12">Ku-band (12 / 14 GHz · GEO)</option>
          <option value="ka_20" selected>Ka-band (20 / 30 GHz · GEO)</option>
          <option value="q_40">Q-band (40 / 48 GHz · GEO)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-lb-exc">Availability / Exceedance</label>
        <select id="sel-lb-exc">
          <option value="1.0">1% exceedance (99% avail.)</option>
          <option value="0.1" selected>0.1% exceedance (99.9% avail.)</option>
          <option value="0.01">0.01% exceedance (99.99% avail.)</option>
        </select>
      </div>
    </div>
    <div class="kpis" id="kpis-link"></div>
    <div class="charts-grid">
      <article class="chart-card">
        <div class="chart-head">
          <h2>ITU-R Slant-Path Attenuation vs. Elevation</h2>
          <span class="sub">P.618-13 rain + P.676 gas + P.840 cloud + scintillation</span>
        </div>
        <div class="legend-row" id="link-c1-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-link-1"></canvas></div>
        <div class="hover-readout" id="ro-link-1">Move cursor across chart to inspect attenuation breakdown.</div>
      </article>
      <article class="chart-card">
        <div class="chart-head">
          <h2>End-to-End Link Margin vs. Elevation</h2>
          <span class="sub">Transparent bent-pipe vs. regenerative onboard demod</span>
        </div>
        <div class="legend-row" id="link-c2-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-link-2"></canvas></div>
        <div class="hover-readout" id="ro-link-2">Move cursor across chart to inspect link margins.</div>
      </article>
    </div>
  </section>

  <!-- TAB 3: CIVILIAN GSO COORDINATION & TWTA BACKOFF -->
  <section class="tab-panel" id="panel-coord" role="tabpanel" aria-labelledby="tab-coord" hidden>
    <div class="controls">
      <div class="control">
        <label for="sel-asi-mask">ITU-R Earth-Station Sidelobe Mask</label>
        <select id="sel-asi-mask">
          <option value="S.580">ITU-R S.580-6 (29 − 25 log φ)</option>
          <option value="S.465">ITU-R S.465-6 (32 − 25 log φ)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-asi-dish">Dish Diameter &amp; Band</label>
        <select id="sel-asi-dish">
          <option value="1.8|12">1.8 m · Ku-band (12 GHz)</option>
          <option value="2.4|12" selected>2.4 m · Ku-band (12 GHz)</option>
          <option value="3.7|12">3.7 m · Ku-band (12 GHz)</option>
          <option value="1.8|20">1.8 m · Ka-band (20 GHz)</option>
          <option value="2.4|20">2.4 m · Ka-band (20 GHz)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-coord-view">Right Chart View</label>
        <select id="sel-coord-view">
          <option value="twta" selected>Saleh TWTA Output Backoff vs. Input Backoff</option>
          <option value="envelope">Earth-Station Off-Axis Gain Envelope (1.5°–30°)</option>
        </select>
      </div>
    </div>
    <div class="kpis" id="kpis-coord"></div>
    <div class="charts-grid">
      <article class="chart-card">
        <div class="chart-head">
          <h2>GSO Adjacent-Satellite C/I vs. Slot Spacing</h2>
          <span class="sub">Topocentric off-axis discrimination between equal-EIRP GSO slots</span>
        </div>
        <div class="legend-row" id="coord-c1-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-coord-1"></canvas></div>
        <div class="hover-readout" id="ro-coord-1">Move cursor across chart to inspect C/I vs. orbital separation.</div>
      </article>
      <article class="chart-card">
        <div class="chart-head">
          <h2 id="coord-c2-title">Saleh TWTA Operating-Point Backoff Curve</h2>
          <span class="sub" id="coord-c2-sub">Transponder output backoff (OBO) &amp; compression vs. input backoff (IBO)</span>
        </div>
        <div class="legend-row" id="coord-c2-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-coord-2"></canvas></div>
        <div class="hover-readout" id="ro-coord-2">Move cursor across chart to inspect amplifier backoff or gain mask.</div>
      </article>
    </div>
  </section>

  <!-- TAB 4: 3GPP TR 38.901 & TDL -->
  <section class="tab-panel" id="panel-3gpp" role="tabpanel" aria-labelledby="tab-3gpp" hidden>
    <div class="controls">
      <div class="control">
        <label for="sel-3gpp-scen">TR 38.901 Scenario</label>
        <select id="sel-3gpp-scen">
          <option value="rma">RMa · Rural Macro (35 m BS)</option>
          <option value="uma" selected>UMa · Urban Macro (25 m BS)</option>
          <option value="umi">UMi · Street Canyon (10 m BS)</option>
          <option value="inh">InH · Indoor Office (3 m BS)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-3gpp-freq">Carrier Frequency</label>
        <select id="sel-3gpp-freq">
          <option value="0.7">700 MHz (Sub-1 GHz)</option>
          <option value="3.5" selected>3.5 GHz (5G n78)</option>
          <option value="28">28 GHz (mmWave n257)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-3gpp-o2i">Outdoor-to-Indoor (O2I) Wall</label>
        <select id="sel-3gpp-o2i">
          <option value="none" selected>Outdoor only (0 dB)</option>
          <option value="low_loss">Low-loss building (10 m indoor)</option>
          <option value="high_loss">High-loss IRR glass (10 m indoor)</option>
        </select>
      </div>
      <div class="control">
        <label for="sel-tdl-prof">TDL Multipath Profile &amp; Delay Spread</label>
        <select id="sel-tdl-prof">
          <option value="TDL-A|30">TDL-A (NLOS) · 30 ns</option>
          <option value="TDL-A|100">TDL-A (NLOS) · 100 ns</option>
          <option value="TDL-B|100">TDL-B (NLOS) · 100 ns</option>
          <option value="TDL-C|30">TDL-C (NLOS) · 30 ns</option>
          <option value="TDL-C|100">TDL-C (NLOS) · 100 ns</option>
          <option value="TDL-C|300" selected>TDL-C (NLOS) · 300 ns</option>
          <option value="TDL-D|30">TDL-D (LOS Rician) · 30 ns</option>
          <option value="TDL-D|100">TDL-D (LOS Rician) · 100 ns</option>
          <option value="TDL-E|30">TDL-E (LOS Strong Rician) · 30 ns</option>
          <option value="TDL-E|100">TDL-E (LOS Strong Rician) · 100 ns</option>
        </select>
      </div>
    </div>
    <div class="kpis" id="kpis-3gpp"></div>
    <div class="charts-grid">
      <article class="chart-card">
        <div class="chart-head">
          <h2>3GPP TR 38.901 Path Loss &amp; LOS Probability</h2>
          <span class="sub">Log-distance LOS/NLOS path loss + breakpoint + P(LOS)</span>
        </div>
        <div class="legend-row" id="gpp-c1-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-3gpp-1"></canvas></div>
        <div class="hover-readout" id="ro-3gpp-1">Move cursor across chart to inspect path loss and P(LOS).</div>
      </article>
      <article class="chart-card">
        <div class="chart-head">
          <h2>TDL Frequency-Selective Transfer Function |H(f)|</h2>
          <span class="sub">3 seeded channel realizations across 40 MHz bandwidth</span>
        </div>
        <div class="legend-row" id="gpp-c2-leg"></div>
        <div class="canvas-wrap"><canvas id="cv-3gpp-2"></canvas></div>
        <div class="hover-readout" id="ro-3gpp-2">Move cursor across chart to inspect frequency-selective fading.</div>
      </article>
    </div>
  </section>

  <footer class="prov" id="prov-footer"></footer>
</main>

<script id="comms-satcom-data" type="application/json">__DATA_JSON__</script>
<script>
(function () {
  "use strict";
  const DATA = JSON.parse(document.getElementById("comms-satcom-data").textContent);

  // Verifiable provenance banner
  const prov = DATA.provenance;
  const shortSha = prov.source_commit.slice(0, 12);
  const shortDigest = prov.payload_sha256.slice(0, 16);
  document.getElementById("prov-short").innerHTML =
    `Source: <code>${prov.source_repo}@${shortSha}</code> (${prov.source_tree_clean ? "clean" : "dirty"}) · ` +
    `SHA-256: <code>${shortDigest}…</code> · <a href="manifest.json">manifest.json</a>`;
  document.getElementById("prov-footer").innerHTML =
    `<span><strong>Verifiable provenance:</strong> Computed by <code>${prov.modules.join(", ")}</code> from clean commit <code>${prov.source_commit}</code> (full payload SHA-256 <code>${prov.payload_sha256}</code>, <a href="manifest.json">reproducible manifest</a>).</span>` +
    `<span>${prov.classification}. Not representative of any fielded military or commercial system.</span>`;

  // Tab switching + hash routing + compact ?embed=1 mode
  if (new URLSearchParams(window.location.search).get("embed") === "1") {
    document.body.classList.add("embed-mode");
  }
  const tabBtns = Array.from(document.querySelectorAll(".tab-btn"));
  const tabPanels = Array.from(document.querySelectorAll(".tab-panel"));
  const validTabIds = new Set(tabBtns.map((b) => b.id));
  function activateTab(id, syncHash) {
    if (!validTabIds.has(id)) return;
    tabBtns.forEach((b) => {
      const active = b.id === id;
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    tabPanels.forEach((p) => {
      p.hidden = p.getAttribute("aria-labelledby") !== id;
    });
    const shortHash = "#" + id.replace(/^tab-/, "");
    if (syncHash && window.location.hash !== shortHash) {
      history.replaceState(null, "", shortHash);
    }
    renderActive();
  }
  // Deep links name a tab without matching an element id (#orbit rather than #tab-orbit), so
  // following one never moves keyboard focus into this page when it is embedded. The older
  // #tab-orbit form is still accepted.
  function applyHashTab() {
    const h = (window.location.hash || "").replace(/^#/, "");
    const id = validTabIds.has("tab-" + h) ? "tab-" + h : h;
    if (validTabIds.has(id)) activateTab(id, false);
  }
  tabBtns.forEach((b) => b.addEventListener("click", () => activateTab(b.id, true)));
  window.addEventListener("hashchange", applyHashTab);

  // Reusable responsive 2D line chart with hover cursor
  const chartStates = new WeakMap();

  function drawChart(canvas, cfg) {
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(rect.width);
    const h = Math.round(rect.height);
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
      canvas.width = w * dpr;
      canvas.height = h * dpr;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 54, r: cfg.y2 ? 54 : 18, t: 16, b: 36 };
    const pw = w - pad.l - pad.r;
    const ph = h - pad.t - pad.b;

    const xs = cfg.x;
    const logX = Boolean(cfg.logX);
    const xMin = logX ? Math.log10(Math.min(...xs)) : Math.min(...xs);
    const xMax = logX ? Math.log10(Math.max(...xs)) : Math.max(...xs);
    const mapX = (v) => pad.l + ((logX ? Math.log10(v) : v) - xMin) / Math.max(xMax - xMin, 1e-9) * pw;

    const primarySeries = cfg.series.filter((s) => !s.axis2);
    const secondarySeries = cfg.series.filter((s) => s.axis2);

    function bounds(list, fixedMin, fixedMax) {
      let lo = Infinity, hi = -Infinity;
      list.forEach((s) => s.y.forEach((v) => { if (Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }));
      if (fixedMin !== undefined) lo = fixedMin;
      if (fixedMax !== undefined) hi = fixedMax;
      if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= lo) { lo = 0; hi = 1; }
      const span = hi - lo;
      return [fixedMin !== undefined ? lo : lo - span * 0.06, fixedMax !== undefined ? hi : hi + span * 0.08];
    }

    const [y1Min, y1Max] = bounds(primarySeries, cfg.y1Min, cfg.y1Max);
    const mapY1 = (v) => pad.t + ph - ((v - y1Min) / Math.max(y1Max - y1Min, 1e-9)) * ph;

    let y2Min = 0, y2Max = 1, mapY2 = mapY1;
    if (secondarySeries.length) {
      [y2Min, y2Max] = bounds(secondarySeries, cfg.y2Min, cfg.y2Max);
      mapY2 = (v) => pad.t + ph - ((v - y2Min) / Math.max(y2Max - y2Min, 1e-9)) * ph;
    }

    // Grid
    ctx.strokeStyle = "rgba(154,176,196,0.14)";
    ctx.lineWidth = 1;
    ctx.font = "11px system-ui, sans-serif";
    ctx.fillStyle = "#9ab0c4";

    const yTicks = 5;
    for (let i = 0; i <= yTicks; i++) {
      const f = i / yTicks;
      const y = pad.t + ph - f * ph;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(pad.l + pw, y);
      ctx.stroke();
      const val = y1Min + f * (y1Max - y1Min);
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ctx.fillText(val.toFixed(Math.abs(y1Max - y1Min) >= 20 ? 0 : 1), pad.l - 6, y);
      if (secondarySeries.length) {
        const val2 = y2Min + f * (y2Max - y2Min);
        ctx.textAlign = "left";
        ctx.fillText(val2.toFixed(Math.abs(y2Max - y2Min) >= 20 ? 0 : 1), pad.l + pw + 6, y);
      }
    }

    // X ticks
    const xTicks = 5;
    for (let i = 0; i <= xTicks; i++) {
      const f = i / xTicks;
      const x = pad.l + f * pw;
      ctx.beginPath();
      ctx.moveTo(x, pad.t);
      ctx.lineTo(x, pad.t + ph);
      ctx.stroke();
      const raw = xMin + f * (xMax - xMin);
      const xv = logX ? Math.pow(10, raw) : raw;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.fillText(xv >= 100 ? Math.round(xv).toString() : xv.toFixed(xv < 10 ? 1 : 0), x, pad.t + ph + 6);
    }

    // Axis labels
    ctx.fillStyle = "#9ab0c4";
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.fillText(cfg.xLabel || "", pad.l + pw / 2, h - 3);

    ctx.save();
    ctx.translate(13, pad.t + ph / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText(cfg.y1Label || "", 0, 0);
    ctx.restore();

    if (cfg.y2Label) {
      ctx.save();
      ctx.translate(w - 13, pad.t + ph / 2);
      ctx.rotate(Math.PI / 2);
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.fillText(cfg.y2Label, 0, 0);
      ctx.restore();
    }

    if (cfg.zeroLine && y1Min < 0 && y1Max > 0) {
      const y0 = mapY1(0);
      ctx.save();
      ctx.strokeStyle = "rgba(240,113,103,0.7)";
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(pad.l, y0);
      ctx.lineTo(pad.l + pw, y0);
      ctx.stroke();
      ctx.restore();
    }

    if (cfg.vMarker && cfg.vMarker.x >= Math.min(...xs) && cfg.vMarker.x <= Math.max(...xs)) {
      const xm = mapX(cfg.vMarker.x);
      ctx.save();
      ctx.strokeStyle = "rgba(242,193,78,0.6)";
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(xm, pad.t);
      ctx.lineTo(xm, pad.t + ph);
      ctx.stroke();
      ctx.fillStyle = "#f2c14e";
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      ctx.fillText(cfg.vMarker.label, Math.min(xm + 4, pad.l + pw - 90), pad.t + 4);
      ctx.restore();
    }

    cfg.series.forEach((s) => {
      const my = s.axis2 ? mapY2 : mapY1;
      ctx.save();
      ctx.strokeStyle = s.color;
      ctx.lineWidth = s.width || 2;
      if (s.dashed) ctx.setLineDash([6, 4]);
      ctx.beginPath();
      s.y.forEach((v, idx) => {
        const px = mapX(xs[idx]);
        const py = my(v);
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.restore();
    });

    const st = chartStates.get(canvas) || {};
    st.cfg = cfg;
    st.pad = pad;
    st.pw = pw;
    st.ph = ph;
    st.mapX = mapX;
    st.mapY1 = mapY1;
    st.mapY2 = mapY2;
    chartStates.set(canvas, st);

    if (typeof st.hoverIdx === "number" && st.hoverIdx >= 0 && st.hoverIdx < xs.length) {
      const idx = st.hoverIdx;
      const hx = mapX(xs[idx]);
      ctx.save();
      ctx.strokeStyle = "rgba(232,240,246,0.45)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(hx, pad.t);
      ctx.lineTo(hx, pad.t + ph);
      ctx.stroke();
      cfg.series.forEach((s) => {
        const my = s.axis2 ? mapY2 : mapY1;
        ctx.fillStyle = s.color;
        ctx.beginPath();
        ctx.arc(hx, my(s.y[idx]), 4, 0, Math.PI * 2);
        ctx.fill();
      });
      ctx.restore();
    }
  }

  function bindHover(canvas, readoutEl) {
    if (canvas.dataset.hoverBound) return;
    canvas.dataset.hoverBound = "1";
    canvas.addEventListener("mousemove", (ev) => {
      const st = chartStates.get(canvas);
      if (!st || !st.cfg) return;
      const rect = canvas.getBoundingClientRect();
      const mx = ev.clientX - rect.left;
      const xs = st.cfg.x;
      let best = 0, bestDist = Infinity;
      for (let i = 0; i < xs.length; i++) {
        const d = Math.abs(st.mapX(xs[i]) - mx);
        if (d < bestDist) { bestDist = d; best = i; }
      }
      st.hoverIdx = best;
      drawChart(canvas, st.cfg);
      if (readoutEl) {
        const xVal = xs[best];
        const parts = st.cfg.series.map((s) => `${s.name}: ${s.y[best].toFixed(2)}${s.unit || ""}`);
        readoutEl.textContent = `${st.cfg.xUnit || "x"} = ${xVal} · ` + parts.join(" · ");
      }
    });
    canvas.addEventListener("mouseleave", () => {
      const st = chartStates.get(canvas);
      if (!st || !st.cfg) return;
      st.hoverIdx = null;
      drawChart(canvas, st.cfg);
    });
  }

  function setLegend(el, series) {
    el.innerHTML = series
      .map((s) => `<span class="legend-item"><span class="swatch" style="background:${s.color}"></span>${s.name}</span>`)
      .join("");
  }

  function setKpis(el, items) {
    el.innerHTML = items
      .map((k) => `<div class="kpi"><div class="k">${k.k}</div><div class="v">${k.v}</div><div class="s">${k.s}</div></div>`)
      .join("");
  }

  // ---- TAB 1: ORBITS ----
  function renderOrbit() {
    const key = document.getElementById("sel-orbit").value;
    const fGhz = parseFloat(document.getElementById("sel-orbit-band").value);
    const o = DATA.orbits[key];
    const c1 = document.getElementById("cv-orbit-1");
    const c2 = document.getElementById("cv-orbit-2");
    bindHover(c1, document.getElementById("ro-orbit-1"));
    bindHover(c2, document.getElementById("ro-orbit-2"));

    if (o.is_geo) {
      setKpis(document.getElementById("kpis-orbit"), [
        { k: "Elevation (32.3° N)", v: `${o.site_elevation_deg.toFixed(1)}°`, s: "Steady look angle to 101° W" },
        { k: "Slant Range", v: `${o.site_slant_range_km.toLocaleString()} km`, s: "Earth-to-GEO path" },
        { k: "One-Way Delay", v: `${o.one_way_delay_ms.toFixed(1)} ms`, s: `RTT ${o.rtt_transparent_ms.toFixed(0)} ms (bent-pipe)` },
        { k: "Nominal Doppler", v: "0.0 kHz", s: "Zero for ideal circular GEO" },
      ]);
      document.getElementById("orbit-c1-title").textContent = "GEO Elevation vs. Terminal Latitude";
      document.getElementById("orbit-c1-sub").textContent = "Along 110.8° W meridian looking to 101° W slot";
      const s1 = [
        { name: "Elevation", y: o.lat_elevation_deg, color: "#7fd3cf", unit: "°" },
        { name: "Slant Range", y: o.lat_slant_range_km, color: "#f2c14e", axis2: true, unit: " km" },
      ];
      setLegend(document.getElementById("orbit-c1-leg"), s1);
      drawChart(c1, {
        x: o.lat_sweep_deg, xLabel: "Terminal Latitude (deg)", xUnit: "Lat",
        y1Label: "Elevation (deg)", y2Label: "Slant Range (km)", y2: true, series: s1,
      });

      document.getElementById("orbit-c2-title").textContent = "GEO One-Way Propagation Delay vs. Latitude";
      document.getElementById("orbit-c2-sub").textContent = "Speed-of-light delay from ground terminal to GEO";
      const s2 = [{ name: "One-Way Delay", y: o.lat_one_way_ms, color: "#58d68d", unit: " ms" }];
      setLegend(document.getElementById("orbit-c2-leg"), s2);
      drawChart(c2, {
        x: o.lat_sweep_deg, xLabel: "Terminal Latitude (deg)", xUnit: "Lat",
        y1Label: "One-Way Delay (ms)", series: s2,
      });
    } else {
      const peakDoppKhz = o.max_doppler_ppm * fGhz;
      const peakRateHzs = o.overhead_rate_ppm_s * fGhz * 1e3;
      setKpis(document.getElementById("kpis-orbit"), [
        { k: "Max Elevation", v: `${o.max_elevation_deg.toFixed(1)}°`, s: `${o.passes_per_day} passes / 24 h above 10°` },
        { k: "Pass Duration", v: `${(o.pass_duration_s / 60).toFixed(1)} min`, s: `${o.min_slant_range_km}–${o.max_slant_range_km} km range` },
        { k: "One-Way Delay", v: `${o.one_way_delay_min_ms.toFixed(2)} ms`, s: `RTT ${o.rtt_transparent_min_ms.toFixed(1)} ms (transp.)` },
        { k: `Peak Doppler (${fGhz} GHz)`, v: `±${peakDoppKhz.toFixed(1)} kHz`, s: `Overhead rate ${peakRateHzs.toFixed(0)} Hz/s` },
      ]);
      document.getElementById("orbit-c1-title").textContent = "Pass Elevation & Slant Range";
      document.getElementById("orbit-c1-sub").textContent = "Highest 24 h pass above 10° mask (32.3° N terminal)";
      const s1 = [
        { name: "Elevation", y: o.elevation_deg, color: "#7fd3cf", unit: "°" },
        { name: "Slant Range", y: o.slant_range_km, color: "#f2c14e", axis2: true, unit: " km" },
      ];
      setLegend(document.getElementById("orbit-c1-leg"), s1);
      drawChart(c1, {
        x: o.t_rel_s, xLabel: "Time Since AOS (s)", xUnit: "t",
        y1Label: "Elevation (deg)", y2Label: "Slant Range (km)", y2: true, series: s1,
      });

      document.getElementById("orbit-c2-title").textContent = `Doppler Shift & Rate at ${fGhz} GHz`;
      document.getElementById("orbit-c2-sub").textContent = "Exact orbital range-rate S-curve from link_kinematics";
      const doppKhz = o.doppler_ppm.map((p) => p * fGhz);
      const rateHzs = o.doppler_rate_ppm_s.map((r) => r * fGhz * 1e3);
      const s2 = [
        { name: "Doppler Shift", y: doppKhz, color: "#58d68d", unit: " kHz" },
        { name: "Doppler Rate", y: rateHzs, color: "#f07167", axis2: true, dashed: true, unit: " Hz/s" },
      ];
      setLegend(document.getElementById("orbit-c2-leg"), s2);
      drawChart(c2, {
        x: o.t_rel_s, xLabel: "Time Since AOS (s)", xUnit: "t",
        y1Label: "Doppler Shift (kHz)", y2Label: "Doppler Rate (Hz/s)", y2: true, zeroLine: true, series: s2,
      });
    }
  }

  // ---- TAB 2: LINK BUDGET ----
  function renderLink() {
    const ck = document.getElementById("sel-lb-climate").value;
    const bk = document.getElementById("sel-lb-band").value;
    const ek = document.getElementById("sel-lb-exc").value;
    const sw = DATA.link_budget.sweeps[`${ck}|${bk}|${ek}`];
    const bInfo = DATA.link_budget.bands[bk];
    const elev = DATA.link_budget.elev_deg;
    const idx30 = elev.indexOf(30);

    setKpis(document.getElementById("kpis-link"), [
      { k: "Total Loss @ 30°", v: `${sw.total_db[idx30].toFixed(2)} dB`, s: `Rain ${sw.rain_db[idx30].toFixed(2)} · Gas ${sw.gas_db[idx30].toFixed(2)} dB` },
      { k: "End-to-End C/N₀ @ 30°", v: `${sw.cn0_transparent_dbhz[idx30].toFixed(1)} dB-Hz`, s: `${bInfo.rate_mbps} Mbps synthetic carrier` },
      { k: "Transparent Margin @ 30°", v: `${sw.margin_transparent_db[idx30] >= 0 ? "+" : ""}${sw.margin_transparent_db[idx30].toFixed(2)} dB`, s: `Req Eb/N0 = ${bInfo.req_ebn0_db} dB` },
      { k: "Regenerative Margin @ 30°", v: `${sw.margin_regenerative_db[idx30] >= 0 ? "+" : ""}${sw.margin_regenerative_db[idx30].toFixed(2)} dB`, s: "Onboard demod decouples hops" },
    ]);

    const c1 = document.getElementById("cv-link-1");
    const c2 = document.getElementById("cv-link-2");
    bindHover(c1, document.getElementById("ro-link-1"));
    bindHover(c2, document.getElementById("ro-link-2"));

    const s1 = [
      { name: "Total (P.618)", y: sw.total_db, color: "#f07167", width: 2.5, unit: " dB" },
      { name: "Rain", y: sw.rain_db, color: "#f2c14e", unit: " dB" },
      { name: "Gas (P.676)", y: sw.gas_db, color: "#7fd3cf", unit: " dB" },
      { name: "Cloud (P.840)", y: sw.cloud_db, color: "#b39ddb", dashed: true, unit: " dB" },
      { name: "Scintillation", y: sw.scint_db, color: "#58d68d", dashed: true, unit: " dB" },
    ];
    setLegend(document.getElementById("link-c1-leg"), s1);
    drawChart(c1, {
      x: elev, xLabel: "Elevation Angle (deg)", xUnit: "El",
      y1Label: "Downlink Loss (dB)", y1Min: 0, series: s1,
    });

    const s2 = [
      { name: "Regenerative Payload", y: sw.margin_regenerative_db, color: "#58d68d", width: 2.4, unit: " dB" },
      { name: "Transparent Payload", y: sw.margin_transparent_db, color: "#7fd3cf", width: 2.4, unit: " dB" },
    ];
    setLegend(document.getElementById("link-c2-leg"), s2);
    drawChart(c2, {
      x: elev, xLabel: "Elevation Angle (deg)", xUnit: "El",
      y1Label: "Link Margin (dB)", zeroLine: true, series: s2,
    });
  }

  // ---- TAB 3: CIVILIAN GSO COORDINATION & TWTA BACKOFF ----
  function renderCoord() {
    const mask = document.getElementById("sel-asi-mask").value;
    const dishBand = document.getElementById("sel-asi-dish").value;
    const view = document.getElementById("sel-coord-view").value;

    const asi = DATA.coordination.asi[`${mask}|${dishBand}`];
    const twta = DATA.coordination.twta_backoff;
    const idx2deg = DATA.coordination.slot_sep_deg.indexOf(2.0);
    const idxIbo3 = twta.ibo_db.indexOf(3.0);
    const idxIbo6 = twta.ibo_db.indexOf(6.0);

    setKpis(document.getElementById("kpis-coord"), [
      { k: "On-Axis Gain", v: `${asi.on_axis_gain_dbi.toFixed(1)} dBi`, s: `D/λ = ${asi.d_over_lambda.toFixed(1)} (${mask})` },
      { k: "Downlink C/I @ 2° Slot", v: `${asi.c_over_i_db[idx2deg].toFixed(1)} dB`, s: `Topocentric angle ${asi.topo_off_axis_deg[idx2deg].toFixed(2)}°` },
      { k: "TWTA OBO @ 3 dB IBO", v: `${twta.obo_db[idxIbo3].toFixed(2)} dB`, s: "Near-saturated single-carrier operating point" },
      { k: "TWTA OBO @ 6 dB IBO", v: `${twta.obo_db[idxIbo6].toFixed(2)} dB`, s: "Backed-off quasi-linear operating point" },
    ]);

    const c1 = document.getElementById("cv-coord-1");
    const c2 = document.getElementById("cv-coord-2");
    bindHover(c1, document.getElementById("ro-coord-1"));
    bindHover(c2, document.getElementById("ro-coord-2"));

    const s1 = [
      { name: `Downlink C/I (${mask})`, y: asi.c_over_i_db, color: "#7fd3cf", width: 2.5, unit: " dB" },
      { name: "Topocentric Off-Axis", y: asi.topo_off_axis_deg, color: "#f2c14e", axis2: true, dashed: true, unit: "°" },
    ];
    setLegend(document.getElementById("coord-c1-leg"), s1);
    drawChart(c1, {
      x: DATA.coordination.slot_sep_deg, xLabel: "GSO Orbital Slot Spacing (deg)", xUnit: "Δλ",
      y1Label: "Downlink C/I (dB)", y2Label: "Off-Axis Angle (deg)", y2: true, series: s1,
    });

    if (view === "twta") {
      document.getElementById("coord-c2-title").textContent = "Saleh TWTA Operating-Point Backoff Curve";
      document.getElementById("coord-c2-sub").textContent = "Output power relative to saturation vs. input backoff (IBO)";
      const s2 = [
        { name: "TWTA Output (-OBO)", y: twta.pout_rel_sat_db, color: "#58d68d", width: 2.5, unit: " dB" },
        { name: "Ideal Linear Ref (-IBO)", y: twta.linear_ref_db, color: "#9ab0c4", dashed: true, width: 1.6, unit: " dB" },
        { name: "Output Backoff (OBO)", y: twta.obo_db, color: "#f2c14e", axis2: true, width: 2.0, unit: " dB" },
      ];
      setLegend(document.getElementById("coord-c2-leg"), s2);
      drawChart(c2, {
        x: twta.ibo_db, xLabel: "Input Backoff IBO (dB from saturation)", xUnit: "IBO",
        y1Label: "Output Power Rel. Sat (dB)", y2Label: "OBO (dB)", y2: true, series: s2,
      });
    } else {
      document.getElementById("coord-c2-title").textContent = `Earth-Station Sidelobe Envelope (${mask})`;
      document.getElementById("coord-c2-sub").textContent = "Off-axis reference gain envelope from 1.5° to 30°";
      const s2 = [
        { name: `${mask} Gain Envelope`, y: asi.off_axis_gain_dbi, color: "#7fd3cf", width: 2.5, unit: " dBi" },
      ];
      setLegend(document.getElementById("coord-c2-leg"), s2);
      drawChart(c2, {
        x: DATA.coordination.off_axis_deg, xLabel: "Off-Axis Angle φ (deg)", xUnit: "φ",
        y1Label: "Reference Gain (dBi)", zeroLine: true, series: s2,
      });
    }
  }

  // ---- TAB 4: 3GPP TR 38.901 & TDL ----
  function render3gpp() {
    const sk = document.getElementById("sel-3gpp-scen").value;
    const fk = document.getElementById("sel-3gpp-freq").value;
    const o2iKey = document.getElementById("sel-3gpp-o2i").value;
    const tdlKey = document.getElementById("sel-tdl-prof").value;

    const curve = DATA.tr38901.curves[`${sk}|${fk}`];
    const o2i = DATA.tr38901.o2i[fk][o2iKey];
    const tdl = DATA.tdl.cases[tdlKey];

    const plLos = curve.pl_los_db.map((v) => +(v + o2i.loss_db).toFixed(2));
    const plNlos = curve.pl_nlos_db.map((v) => +(v + o2i.loss_db).toFixed(2));
    const midIdx = Math.floor(curve.d2d_m.length / 2);

    const kStr = tdl.k_factor_db !== null
      ? `Model K = ${tdl.k_factor_db.toFixed(1)} dB (Rician LOS)`
      : "Rayleigh NLOS (K: N/A)";
    setKpis(document.getElementById("kpis-3gpp"), [
      { k: `Path Loss @ ${Math.round(curve.d2d_m[midIdx])} m`, v: `${plLos[midIdx].toFixed(1)} / ${plNlos[midIdx].toFixed(1)} dB`, s: "LOS / NLOS (+ O2I wall loss)" },
      { k: "O2I Wall Penetration", v: `${o2i.loss_db.toFixed(1)} dB`, s: `Shadowing σ_SF = ${curve.sf_los_db}/${curve.sf_nlos_db} dB` },
      { k: "TDL Profile", v: `${tdl.n_taps} taps`, s: `${kStr} · RMS DS = ${tdl.rms_ds_ns.toFixed(1)} ns` },
      { k: "Coherence BW (~1/5σ)", v: `${(1000 / (5 * tdl.rms_ds_ns)).toFixed(2)} MHz`, s: `Mean excess delay ${tdl.mean_delay_ns.toFixed(1)} ns` },
    ]);

    const c1 = document.getElementById("cv-3gpp-1");
    const c2 = document.getElementById("cv-3gpp-2");
    bindHover(c1, document.getElementById("ro-3gpp-1"));
    bindHover(c2, document.getElementById("ro-3gpp-2"));

    const s1 = [
      { name: "NLOS Path Loss", y: plNlos, color: "#f07167", width: 2.3, unit: " dB" },
      { name: "LOS Path Loss", y: plLos, color: "#7fd3cf", width: 2.3, unit: " dB" },
      { name: "P(LOS)", y: curve.p_los, color: "#f2c14e", axis2: true, dashed: true, unit: "" },
    ];
    setLegend(document.getElementById("gpp-c1-leg"), s1);
    drawChart(c1, {
      x: curve.d2d_m, logX: true, xLabel: "2D Ground Distance (m, log scale)", xUnit: "d2D",
      y1Label: "Path Loss (dB)", y2Label: "LOS Probability", y2: true, y2Min: 0, y2Max: 1,
      vMarker: curve.breakpoint_m ? { x: curve.breakpoint_m, label: `d_BP = ${Math.round(curve.breakpoint_m)} m` } : null,
      series: s1,
    });

    const s2 = [
      { name: "Realization 1", y: tdl.h_mag_db[0], color: "#7fd3cf", width: 2.0, unit: " dB" },
      { name: "Realization 2", y: tdl.h_mag_db[1], color: "#f2c14e", width: 1.6, unit: " dB" },
      { name: "Realization 3", y: tdl.h_mag_db[2], color: "#b39ddb", width: 1.4, dashed: true, unit: " dB" },
    ];
    setLegend(document.getElementById("gpp-c2-leg"), s2);
    drawChart(c2, {
      x: DATA.tdl.freq_mhz, xLabel: "Baseband Frequency Offset (MHz)", xUnit: "Δf",
      y1Label: "|H(f)| Magnitude (dB)", y1Min: -30, y1Max: 10, zeroLine: true, series: s2,
    });
  }

  function renderActive() {
    if (!document.getElementById("panel-orbit").hidden) renderOrbit();
    if (!document.getElementById("panel-link").hidden) renderLink();
    if (!document.getElementById("panel-coord").hidden) renderCoord();
    if (!document.getElementById("panel-3gpp").hidden) render3gpp();
  }

  document.querySelectorAll("select").forEach((el) => el.addEventListener("change", renderActive));
  window.addEventListener("resize", renderActive);
  applyHashTab();
  renderActive();
})();
</script>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--radar-repo",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "chatterguru-radar-eccm-sandbox",
        help="Path to chatterguru-radar-eccm-sandbox repository",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "demos" / "s3" / "comms-satcom" / "index.html",
        help="Output HTML path",
    )
    ap.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Permit generation from a dirty radar checkout (marks source_tree_clean=false)",
    )
    args = ap.parse_args()

    payload = build_dataset(args.radar_repo, allow_dirty=args.allow_dirty)
    data_json = json.dumps(payload, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    html = HTML_TEMPLATE.replace("__DATA_JSON__", data_json)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html, encoding="utf-8", newline="\n")

    html_sha256 = hashlib.sha256(args.out.read_bytes()).hexdigest()
    manifest = {
        "schema": payload["provenance"]["schema"],
        "source_repo": payload["provenance"]["source_repo"],
        "source_commit": payload["provenance"]["source_commit"],
        "source_tree_clean": payload["provenance"]["source_tree_clean"],
        "modules": payload["provenance"]["modules"],
        "scope": payload["provenance"]["scope"],
        "classification": payload["provenance"]["classification"],
        "payload_sha256": payload["provenance"]["payload_sha256"],
        "html_file": args.out.name,
        "html_sha256": html_sha256,
    }
    manifest_path = args.out.parent / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    print(
        f"wrote {args.out} ({len(html.encode('utf-8')) / 1024:.1f} KB) + {manifest_path.name} "
        f"from {manifest['source_repo']}@{manifest['source_commit'][:12]} "
        f"(clean={manifest['source_tree_clean']}) [payload_sha256:{manifest['payload_sha256'][:16]}]"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
