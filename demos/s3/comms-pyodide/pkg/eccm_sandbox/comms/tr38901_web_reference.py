"""The S³ web lanes' shared civilian reference workload: a TR 38.901 sweep plus TDL fading.

One definition of the WEB-09 common workload (epic #2394) that every lane runs: the
WEB-08 Streamlit lab, the job API's ``comms.tr38901_tdl`` model (WEB-04/WEB-05) and the
WEB-09 parity harness. Keeping it in one function means cross-lane comparisons measure
the lanes, not two copies of the code.

The sweep evaluates large-scale path loss (LOS and NLOS), LOS probability and the
breakpoint distance over 60 log-spaced distances, adds optional O2I building loss, and
draws three TDL frequency responses (161 points over ±20 MHz) at t = 0 with a fixed seed.
Inapplicable values are explicit ``None``: ``breakpoint_m`` for InH and ``k_factor_db``
for the NLOS profiles TDL-A/B/C.

Differs from ``comms.tr38901_large_scale`` and ``comms.tr38901_tdl``: it derives no
formulas; it only calls them and shapes a JSON-safe result.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from eccm_sandbox.comms.tr38901_large_scale import (
    O2IBuildingModel,
    Tr38901Scenario,
    los_probability,
    o2i_building_loss_db,
    path_loss_db,
)
from eccm_sandbox.comms.tr38901_tdl import (
    TdlProfile,
    max_doppler_hz,
    tdl_frequency_response,
    tdl_power_delay_profile,
    tdl_tap_gains,
)

RESULT_SCHEMA = "s3-comms-tdl-v1"
SCENARIO_CHOICES = ("RMa", "UMa", "UMi", "InH")
O2I_CHOICES = ("none", "low_loss", "high_loss")
PROFILE_CHOICES = ("TDL-A", "TDL-B", "TDL-C", "TDL-D", "TDL-E")

# The WEB-09 common workload (docs/S3_WEB_DELIVERY_ARCHITECTURE.md §4.3).
REFERENCE_WORKLOAD: dict[str, Any] = {
    "scenario": "UMa",
    "fc_ghz": 3.5,
    "o2i": "none",
    "profile": "TDL-C",
    "delay_spread_ns": 300.0,
    "speed_mps": 15.0,
    "seed": 2026,
}

_SCENARIOS = {
    "RMa": (Tr38901Scenario.RMA, 10.0, 5000.0),
    "UMa": (Tr38901Scenario.UMA, 10.0, 5000.0),
    "UMi": (Tr38901Scenario.UMI_STREET_CANYON, 10.0, 2000.0),
    "InH": (Tr38901Scenario.INH_OFFICE, 2.0, 148.0),
}
_O2I = {"low_loss": O2IBuildingModel.LOW_LOSS, "high_loss": O2IBuildingModel.HIGH_LOSS}
N_DISTANCES = 60
N_REALIZATIONS = 3
FREQ_SPAN_MHZ = 20.0
N_FREQS = 161


def _r(value: float, ndigits: int = 3) -> float:
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"Non-finite numeric value: {v!r}")
    return round(v, ndigits)


def reference_sweep(
    scenario: str,
    fc_ghz: float,
    o2i: str,
    profile: str,
    delay_spread_ns: float,
    speed_mps: float,
    seed: int,
) -> dict[str, Any]:
    """Run the reference sweep; raise ``ValueError`` for unknown choices (the engines check ranges)."""
    if scenario not in _SCENARIOS:
        raise ValueError(f"scenario must be one of {', '.join(SCENARIO_CHOICES)}; got {scenario!r}")
    if o2i not in O2I_CHOICES:
        raise ValueError(f"o2i must be one of {', '.join(O2I_CHOICES)}; got {o2i!r}")
    if profile not in PROFILE_CHOICES:
        raise ValueError(f"profile must be one of {', '.join(PROFILE_CHOICES)}; got {profile!r}")
    scen_enum, dmin, dmax = _SCENARIOS[scenario]
    fc_hz = float(fc_ghz) * 1e9
    dists = np.geomspace(dmin, dmax, N_DISTANCES)

    if o2i == "none":
        o2i_loss, o2i_sf = 0.0, 0.0
    else:
        o2i_loss, o2i_sf = o2i_building_loss_db(_O2I[o2i], fc_hz, 10.0)

    pl_los, pl_nlos, p_los = [], [], []
    bp_m: float | None = None
    sf_los = sf_nlos = 0.0
    for d in dists:
        rl = path_loss_db(scen_enum, fc_hz, float(d), los=True)
        rn = path_loss_db(scen_enum, fc_hz, float(d), los=False)
        pl_los.append(_r(rl.path_loss_db + o2i_loss, 2))
        pl_nlos.append(_r(rn.path_loss_db + o2i_loss, 2))
        p_los.append(_r(los_probability(scen_enum, float(d)), 4))
        bp = rl.breakpoint_distance_m
        bp_m = _r(bp, 1) if (bp is not None and math.isfinite(bp)) else None
        sf_los = _r(rl.shadow_fading_std_db, 2)
        sf_nlos = _r(rn.shadow_fading_std_db, 2)

    pdp = tdl_power_delay_profile(TdlProfile(profile), float(delay_spread_ns) * 1e-9)
    rng = np.random.default_rng(int(seed))
    fd_hz = max_doppler_hz(float(speed_mps), fc_hz)
    gains = tdl_tap_gains(rng, pdp, fd_hz, np.array([0.0]), n_realizations=N_REALIZATIONS)
    freqs_mhz = np.linspace(-FREQ_SPAN_MHZ, FREQ_SPAN_MHZ, N_FREQS)
    h_mat = np.reshape(tdl_frequency_response(pdp, gains, freqs_mhz * 1e6), (N_REALIZATIONS, N_FREQS))
    h_db = [[_r(20.0 * math.log10(max(abs(v), 1e-6)), 2) for v in h_mat[i]] for i in range(N_REALIZATIONS)]
    is_rician = any(float(k) > 0.0 for k in pdp.k_factors)
    k_factor_db = (
        _r(pdp.model_k_factor_db, 2)
        if is_rician and pdp.model_k_factor_db is not None and math.isfinite(pdp.model_k_factor_db)
        else None
    )
    return {
        "schema": RESULT_SCHEMA,
        "d2d_m": [_r(float(d), 2) for d in dists],
        "pl_los_db": pl_los,
        "pl_nlos_db": pl_nlos,
        "p_los": p_los,
        "breakpoint_m": bp_m,
        "o2i_loss_db": _r(o2i_loss, 2),
        "o2i_sf_db": _r(o2i_sf, 2),
        "sf_los_db": sf_los,
        "sf_nlos_db": sf_nlos,
        "tdl": {
            "profile": profile,
            "n_taps": int(pdp.n_taps),
            "fading_type": "rician_los" if is_rician else "rayleigh_nlos",
            "k_factor_db": k_factor_db,
            "rms_ds_ns": _r(pdp.rms_delay_spread_s * 1e9, 2),
            "mean_delay_ns": _r(pdp.mean_delay_s * 1e9, 2),
            "max_doppler_hz": _r(fd_hz, 2),
            "freq_mhz": [_r(float(f), 2) for f in freqs_mhz],
            "h_mag_db": h_db,
        },
    }
