"""COMMS-C1 (#2343): 3GPP TR 38.901 large-scale channel: path loss, LOS probability, shadowing and O2I loss.

Educational reference implementation of the published TR 38.901 (V17) large-scale formulas for the RMa, UMa,
UMi-Street Canyon and InH-Office scenarios:

- path loss and shadow-fading sigma, Table 7.4.1-1 (LOS and NLOS; NLOS is max(PL_LOS, PL'_NLOS));
- LOS probability, Table 7.4.2-1;
- outdoor-to-indoor building penetration (low- and high-loss models) and car penetration, section 7.4.3;
- seeded sampling of one link's LOS state, log-normal shadowing and O2I loss.

Units: frequencies are taken in Hz at the interface; the table formulas use f_c in GHz and distances in metres,
and the breakpoint distances use f_c in Hz with c = 3.0e8 m/s, as in the table notes. Inputs outside each
model's stated range raise ``ValueError`` (fail closed) rather than extrapolate.

Simplifications, all stated in the docs: UMa uses the effective environment height h_E = 1 m (the table's
random h_E draw for UMa is not modelled); the optional simplified NLOS formulas, InH-Factory, spatially
consistent shadowing maps and fast fading (COMMS-C2) are out of scope.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): fictional geometry, no operator parameters,
no claim of real network performance.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math

import numpy as np


TR38901_SPEED_OF_LIGHT_M_S = 3.0e8  # c as used in the TR 38.901 breakpoint-distance notes
EFFECTIVE_ENVIRONMENT_HEIGHT_M = 1.0  # h_E for UMi (always) and UMa (deterministic simplification)


class Tr38901Scenario(str, Enum):
    """TR 38.901 scenarios with a Table 7.4.1-1 path-loss model in this module."""

    RMA = "rma"
    UMA = "uma"
    UMI_STREET_CANYON = "umi_street_canyon"
    INH_OFFICE = "inh_office"


class IndoorOfficeLayout(str, Enum):
    """InH-Office layouts for the Table 7.4.2-1 LOS probability."""

    MIXED = "mixed"
    OPEN = "open"


class O2IBuildingModel(str, Enum):
    """Section 7.4.3 building-penetration models."""

    LOW_LOSS = "low_loss"
    HIGH_LOSS = "high_loss"


# Frequency ranges (Hz). RMa path loss is stated for 0.5-30 GHz; the others for 0.5-100 GHz.
_FREQ_RANGE_HZ = {
    Tr38901Scenario.RMA: (0.5e9, 30.0e9),
    Tr38901Scenario.UMA: (0.5e9, 100.0e9),
    Tr38901Scenario.UMI_STREET_CANYON: (0.5e9, 100.0e9),
    Tr38901Scenario.INH_OFFICE: (0.5e9, 100.0e9),
}
# Base-station heights stated with the UMa and UMi formulas (m).
UMA_BS_HEIGHT_M = 25.0
UMI_BS_HEIGHT_M = 10.0

# Section 7.4.3 O2I constants.
O2I_SIGMA_DB = {O2IBuildingModel.LOW_LOSS: 4.4, O2IBuildingModel.HIGH_LOSS: 6.5}
O2I_INDOOR_LOSS_DB_PER_M = 0.5
CAR_PENETRATION_MEAN_DB = 9.0
CAR_PENETRATION_SIGMA_DB = 5.0
CAR_PENETRATION_FREQ_RANGE_HZ = (0.6e9, 60.0e9)  # section 7.4.3.2: stated for at least 0.6-60 GHz
# d_2D-in is the minimum of two independent uniform draws on [0, max] (section 7.4.3).
_O2I_INDOOR_DISTANCE_MAX_M = {
    Tr38901Scenario.UMA: 25.0,
    Tr38901Scenario.UMI_STREET_CANYON: 25.0,
    Tr38901Scenario.RMA: 10.0,
}


@dataclass(frozen=True)
class PathLossResult:
    """Mean basic path loss and shadow-fading sigma for one link (Table 7.4.1-1)."""

    scenario: Tr38901Scenario
    los: bool
    path_loss_db: float
    shadow_fading_std_db: float
    distance_3d_m: float
    breakpoint_distance_m: float  # d_BP (RMa) or d'_BP (UMa/UMi); nan for InH


@dataclass(frozen=True)
class LargeScaleLinkSample:
    """One seeded draw of a link's large-scale state."""

    los: bool
    los_probability: float
    basic_path_loss_db: float
    shadow_fading_db: float
    o2i_loss_db: float  # building or car penetration, including its own random part; 0 for outdoor
    indoor_distance_2d_m: float
    total_path_loss_db: float


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _finite_positive(value: float, name: str) -> float:
    value = float(value)
    _require(math.isfinite(value) and value > 0.0, f"{name} must be finite and positive")
    return value


def _check_frequency(scenario: Tr38901Scenario, fc_hz: float) -> float:
    fc_hz = _finite_positive(fc_hz, "fc_hz")
    lo, hi = _FREQ_RANGE_HZ[scenario]
    _require(
        lo <= fc_hz <= hi,
        f"TR 38.901 {scenario.value} path loss is stated for {lo / 1e9:g}-{hi / 1e9:g} GHz; got {fc_hz / 1e9:g} GHz",
    )
    return fc_hz


def _check_height(value: float, name: str, lo: float, hi: float, scenario: Tr38901Scenario) -> float:
    value = float(value)
    _require(math.isfinite(value), f"{name} must be finite")
    _require(lo <= value <= hi, f"TR 38.901 {scenario.value} requires {lo:g} m <= {name} <= {hi:g} m; got {value:g}")
    return value


def _finite_non_negative(value: float, name: str) -> float:
    value = float(value)
    _require(math.isfinite(value) and value >= 0.0, f"{name} must be finite and non-negative")
    return value


def distance_3d_m(d2d_m: float, h_bs_m: float, h_ut_m: float) -> float:
    """3D distance from the 2D ground distance and the two antenna heights."""
    d2d = _finite_non_negative(d2d_m, "d2d_m")
    h_bs = _finite_non_negative(h_bs_m, "h_bs_m")
    h_ut = _finite_non_negative(h_ut_m, "h_ut_m")
    return math.hypot(d2d, h_bs - h_ut)


def rma_breakpoint_distance_m(fc_hz: float, h_bs_m: float, h_ut_m: float) -> float:
    """RMa breakpoint d_BP = 2 pi h_BS h_UT f_c / c (Table 7.4.1-1, note 5)."""
    fc_hz = _finite_positive(fc_hz, "fc_hz")
    h_bs_m = _finite_positive(h_bs_m, "h_bs_m")
    h_ut_m = _finite_positive(h_ut_m, "h_ut_m")
    return 2.0 * math.pi * h_bs_m * h_ut_m * fc_hz / TR38901_SPEED_OF_LIGHT_M_S


def urban_breakpoint_distance_m(fc_hz: float, h_bs_m: float, h_ut_m: float) -> float:
    """UMa/UMi breakpoint d'_BP = 4 h'_BS h'_UT f_c / c with h' = h - h_E and h_E = 1 m (note 1).

    Both antennas must sit above the 1 m effective environment height, so d'_BP is positive.
    """
    fc_hz = _finite_positive(fc_hz, "fc_hz")
    h_bs_eff = float(h_bs_m) - EFFECTIVE_ENVIRONMENT_HEIGHT_M
    h_ut_eff = float(h_ut_m) - EFFECTIVE_ENVIRONMENT_HEIGHT_M
    _require(
        math.isfinite(h_bs_eff) and math.isfinite(h_ut_eff) and h_bs_eff > 0.0 and h_ut_eff > 0.0,
        "h_bs_m and h_ut_m must be finite and above the 1 m effective environment height",
    )
    return 4.0 * h_bs_eff * h_ut_eff * fc_hz / TR38901_SPEED_OF_LIGHT_M_S


# ----------------------------------------------------------------------------------------------- path loss


def _rma_pl1(d3d: float, fc_ghz: float, h: float) -> float:
    return (
        20.0 * math.log10(40.0 * math.pi * d3d * fc_ghz / 3.0)
        + min(0.03 * h**1.72, 10.0) * math.log10(d3d)
        - min(0.044 * h**1.72, 14.77)
        + 0.002 * math.log10(h) * d3d
    )


def _rma_los(d2d: float, d3d: float, fc_hz: float, h_bs: float, h_ut: float, h: float) -> tuple[float, float, float]:
    fc_ghz = fc_hz / 1e9
    d_bp = rma_breakpoint_distance_m(fc_hz, h_bs, h_ut)
    if d2d <= d_bp:
        return _rma_pl1(d3d, fc_ghz, h), 4.0, d_bp
    return _rma_pl1(d_bp, fc_ghz, h) + 40.0 * math.log10(d3d / d_bp), 6.0, d_bp


def _rma_nlos_prime(d3d: float, fc_hz: float, h_bs: float, h_ut: float, h: float, w: float) -> float:
    fc_ghz = fc_hz / 1e9
    return (
        161.04
        - 7.1 * math.log10(w)
        + 7.5 * math.log10(h)
        - (24.37 - 3.7 * (h / h_bs) ** 2) * math.log10(h_bs)
        + (43.42 - 3.1 * math.log10(h_bs)) * (math.log10(d3d) - 3.0)
        + 20.0 * math.log10(fc_ghz)
        - (3.2 * math.log10(11.75 * h_ut) ** 2 - 4.97)
    )


def _uma_los(d2d: float, d3d: float, fc_hz: float, h_bs: float, h_ut: float) -> tuple[float, float]:
    fc_ghz = fc_hz / 1e9
    d_bp = urban_breakpoint_distance_m(fc_hz, h_bs, h_ut)
    if d2d <= d_bp:
        return 28.0 + 22.0 * math.log10(d3d) + 20.0 * math.log10(fc_ghz), d_bp
    pl2 = (
        28.0
        + 40.0 * math.log10(d3d)
        + 20.0 * math.log10(fc_ghz)
        - 9.0 * math.log10(d_bp**2 + (h_bs - h_ut) ** 2)
    )
    return pl2, d_bp


def _umi_los(d2d: float, d3d: float, fc_hz: float, h_bs: float, h_ut: float) -> tuple[float, float]:
    fc_ghz = fc_hz / 1e9
    d_bp = urban_breakpoint_distance_m(fc_hz, h_bs, h_ut)
    if d2d <= d_bp:
        return 32.4 + 21.0 * math.log10(d3d) + 20.0 * math.log10(fc_ghz), d_bp
    pl2 = (
        32.4
        + 40.0 * math.log10(d3d)
        + 20.0 * math.log10(fc_ghz)
        - 9.5 * math.log10(d_bp**2 + (h_bs - h_ut) ** 2)
    )
    return pl2, d_bp


def path_loss_db(
    scenario: Tr38901Scenario | str,
    fc_hz: float,
    d2d_m: float,
    *,
    los: bool,
    h_bs_m: float | None = None,
    h_ut_m: float = 1.5,
    avg_building_height_m: float = 5.0,
    street_width_m: float = 20.0,
) -> PathLossResult:
    """Mean basic path loss (dB) and shadow-fading sigma for one TR 38.901 link (Table 7.4.1-1).

    ``h_bs_m`` defaults to the scenario's stated value (RMa 35 m, UMa 25 m, UMi 10 m, InH 3 m). UMa and UMi
    accept only their stated base-station heights. ``avg_building_height_m`` (h) and ``street_width_m`` (W) are
    used by RMa only. Distances are 2D ground distances; the formulas are evaluated at the 3D distance.
    """
    scenario = Tr38901Scenario(scenario)
    _require(isinstance(los, (bool, np.bool_)), "los must be a bool")
    los = bool(los)
    fc_hz = _check_frequency(scenario, fc_hz)
    d2d = float(d2d_m)
    _require(math.isfinite(d2d) and d2d >= 0.0, "d2d_m must be finite and non-negative")
    nan = float("nan")

    if scenario is Tr38901Scenario.INH_OFFICE:
        h_bs = 3.0 if h_bs_m is None else _check_height(h_bs_m, "h_bs_m", 0.0, 10.0, scenario)
        h_ut = _check_height(h_ut_m, "h_ut_m", 0.0, 10.0, scenario)
        d3d = distance_3d_m(d2d, h_bs, h_ut)
        _require(1.0 <= d3d <= 150.0, f"TR 38.901 InH path loss requires 1 m <= d_3D <= 150 m; got {d3d:g}")
        fc_ghz = fc_hz / 1e9
        pl_los = 32.4 + 17.3 * math.log10(d3d) + 20.0 * math.log10(fc_ghz)
        if los:
            return PathLossResult(scenario, True, pl_los, 3.0, d3d, nan)
        pl_nlos = 38.3 * math.log10(d3d) + 17.30 + 24.9 * math.log10(fc_ghz)
        return PathLossResult(scenario, False, max(pl_los, pl_nlos), 8.03, d3d, nan)

    if scenario is Tr38901Scenario.RMA:
        h_bs = 35.0 if h_bs_m is None else _check_height(h_bs_m, "h_bs_m", 10.0, 150.0, scenario)
        h_ut = _check_height(h_ut_m, "h_ut_m", 1.0, 10.0, scenario)
        h = _check_height(avg_building_height_m, "avg_building_height_m", 5.0, 50.0, scenario)
        w = _check_height(street_width_m, "street_width_m", 5.0, 50.0, scenario)
        d_max = 10_000.0 if los else 5_000.0
        _require(10.0 <= d2d <= d_max, f"TR 38.901 RMa {'LOS' if los else 'NLOS'} requires 10 m <= d_2D <= {d_max:g} m")
        d3d = distance_3d_m(d2d, h_bs, h_ut)
        pl_los, sigma_los, d_bp = _rma_los(d2d, d3d, fc_hz, h_bs, h_ut, h)
        if los:
            return PathLossResult(scenario, True, pl_los, sigma_los, d3d, d_bp)
        pl_nlos = _rma_nlos_prime(d3d, fc_hz, h_bs, h_ut, h, w)
        return PathLossResult(scenario, False, max(pl_los, pl_nlos), 8.0, d3d, d_bp)

    stated_h_bs = UMA_BS_HEIGHT_M if scenario is Tr38901Scenario.UMA else UMI_BS_HEIGHT_M
    h_bs = stated_h_bs if h_bs_m is None else float(h_bs_m)
    _require(
        math.isclose(h_bs, stated_h_bs, abs_tol=1e-9),
        f"TR 38.901 {scenario.value} path loss is stated for h_BS = {stated_h_bs:g} m; got {h_bs:g}",
    )
    h_ut = _check_height(h_ut_m, "h_ut_m", 1.5, 22.5, scenario)
    _require(10.0 <= d2d <= 5_000.0, f"TR 38.901 {scenario.value} requires 10 m <= d_2D <= 5000 m; got {d2d:g}")
    d3d = distance_3d_m(d2d, h_bs, h_ut)
    fc_ghz = fc_hz / 1e9
    if scenario is Tr38901Scenario.UMA:
        pl_los, d_bp = _uma_los(d2d, d3d, fc_hz, h_bs, h_ut)
        if los:
            return PathLossResult(scenario, True, pl_los, 4.0, d3d, d_bp)
        pl_nlos = 13.54 + 39.08 * math.log10(d3d) + 20.0 * math.log10(fc_ghz) - 0.6 * (h_ut - 1.5)
        return PathLossResult(scenario, False, max(pl_los, pl_nlos), 6.0, d3d, d_bp)
    pl_los, d_bp = _umi_los(d2d, d3d, fc_hz, h_bs, h_ut)
    if los:
        return PathLossResult(scenario, True, pl_los, 4.0, d3d, d_bp)
    pl_nlos = 35.3 * math.log10(d3d) + 22.4 + 21.3 * math.log10(fc_ghz) - 0.3 * (h_ut - 1.5)
    return PathLossResult(scenario, False, max(pl_los, pl_nlos), 7.82, d3d, d_bp)


# --------------------------------------------------------------------------------------- LOS probability


def los_probability(
    scenario: Tr38901Scenario | str,
    d2d_out_m: float,
    *,
    h_ut_m: float = 1.5,
    indoor_layout: IndoorOfficeLayout | str = IndoorOfficeLayout.MIXED,
) -> float:
    """LOS probability for an outdoor 2D distance (Table 7.4.2-1).

    For an indoor UT, pass the outdoor part d_2D-out of the ground distance. ``h_ut_m`` is used by UMa only
    (its C'(h_UT) term, stated for h_UT <= 23 m); ``indoor_layout`` by InH only, but is validated for all.
    The published UMa expression exceeds 1 (by up to about 0.5%) just beyond 18 m when h_UT > 13 m; it is
    clipped to 1 here.
    """
    scenario = Tr38901Scenario(scenario)
    layout = IndoorOfficeLayout(indoor_layout)
    d = float(d2d_out_m)
    _require(math.isfinite(d) and d >= 0.0, "d2d_out_m must be finite and non-negative")

    if scenario is Tr38901Scenario.RMA:
        return 1.0 if d <= 10.0 else math.exp(-(d - 10.0) / 1000.0)
    if scenario is Tr38901Scenario.UMI_STREET_CANYON:
        return 1.0 if d <= 18.0 else 18.0 / d + math.exp(-d / 36.0) * (1.0 - 18.0 / d)
    if scenario is Tr38901Scenario.UMA:
        h_ut = float(h_ut_m)
        _require(math.isfinite(h_ut) and 0.0 <= h_ut <= 23.0, "UMa LOS probability is stated for h_UT <= 23 m")
        if d <= 18.0:
            return 1.0
        c_prime = 0.0 if h_ut <= 13.0 else ((h_ut - 13.0) / 10.0) ** 1.5
        base = 18.0 / d + math.exp(-d / 63.0) * (1.0 - 18.0 / d)
        return min(1.0, base * (1.0 + c_prime * 5.0 / 4.0 * (d / 100.0) ** 3 * math.exp(-d / 150.0)))
    if layout is IndoorOfficeLayout.MIXED:
        if d <= 1.2:
            return 1.0
        if d < 6.5:
            return math.exp(-(d - 1.2) / 4.7)
        return math.exp(-(d - 6.5) / 32.6) * 0.32
    if d <= 5.0:
        return 1.0
    if d <= 49.0:
        return math.exp(-(d - 5.0) / 70.8)
    return math.exp(-(d - 49.0) / 211.7) * 0.54


# ------------------------------------------------------------------------------------------ O2I losses


def material_penetration_loss_db(material: str, fc_hz: float) -> float:
    """Section 7.4.3 material penetration losses (dB) at f_c: glass, irr_glass, concrete or wood."""
    fc_ghz = _finite_positive(fc_hz, "fc_hz") / 1e9
    table = {
        "glass": 2.0 + 0.2 * fc_ghz,
        "irr_glass": 23.0 + 0.3 * fc_ghz,
        "concrete": 5.0 + 4.0 * fc_ghz,
        "wood": 4.85 + 0.12 * fc_ghz,
    }
    _require(material in table, f"material must be one of {sorted(table)}")
    return table[material]


def o2i_building_loss_db(
    model: O2IBuildingModel | str, fc_hz: float, indoor_distance_2d_m: float
) -> tuple[float, float]:
    """Mean building-penetration loss PL_tw + PL_in (dB) and its sigma_P (section 7.4.3).

    Low loss:  PL_tw = 5 - 10 log10(0.3 * 10^(-L_glass/10) + 0.7 * 10^(-L_concrete/10)), sigma_P = 4.4 dB.
    High loss: PL_tw = 5 - 10 log10(0.7 * 10^(-L_IRRglass/10) + 0.3 * 10^(-L_concrete/10)), sigma_P = 6.5 dB.
    PL_in = 0.5 * d_2D-in in both. Stated for 0.5-100 GHz.
    """
    model = O2IBuildingModel(model)
    fc_hz = _check_frequency(Tr38901Scenario.UMA, fc_hz)
    d_in = float(indoor_distance_2d_m)
    _require(math.isfinite(d_in) and d_in >= 0.0, "indoor_distance_2d_m must be finite and non-negative")
    concrete = material_penetration_loss_db("concrete", fc_hz)
    if model is O2IBuildingModel.LOW_LOSS:
        glass = material_penetration_loss_db("glass", fc_hz)
        mix = 0.3 * 10.0 ** (-glass / 10.0) + 0.7 * 10.0 ** (-concrete / 10.0)
    else:
        irr = material_penetration_loss_db("irr_glass", fc_hz)
        mix = 0.7 * 10.0 ** (-irr / 10.0) + 0.3 * 10.0 ** (-concrete / 10.0)
    pl_tw = 5.0 - 10.0 * math.log10(mix)
    return pl_tw + O2I_INDOOR_LOSS_DB_PER_M * d_in, O2I_SIGMA_DB[model]


# ---------------------------------------------------------------------------------------------- sampling


def sample_large_scale_link(
    rng: np.random.Generator,
    scenario: Tr38901Scenario | str,
    fc_hz: float,
    d2d_m: float,
    *,
    h_bs_m: float | None = None,
    h_ut_m: float = 1.5,
    indoor: bool = False,
    o2i_model: O2IBuildingModel | str = O2IBuildingModel.LOW_LOSS,
    in_car: bool = False,
    indoor_layout: IndoorOfficeLayout | str = IndoorOfficeLayout.MIXED,
    avg_building_height_m: float = 5.0,
    street_width_m: float = 20.0,
) -> LargeScaleLinkSample:
    """Draw one link: LOS state, log-normal shadowing and, for indoor or in-car UTs, penetration loss.

    For an indoor UT, d_2D-in is the minimum of two uniform draws (0-25 m for UMa/UMi, 0-10 m for RMa) and the
    LOS probability uses d_2D-out = d_2D - d_2D-in; the basic path loss uses the full distance. InH has no O2I
    (its base station is indoors). The draw order is fixed, so a seed reproduces the sample. d_2D-in is capped at
    d_2D (a UT cannot be further inside than the link is long), which on very short indoor links sets P_LOS from
    d_2D-out = 0. Both LOS states must be in range, so RMa links stop at the 5 km NLOS limit.
    Only the low-loss building model applies to RMa (section 7.4.3.1). Every input is checked before the
    first draw, so a rejected call leaves ``rng`` untouched.
    """
    scenario = Tr38901Scenario(scenario)
    model = O2IBuildingModel(o2i_model)
    layout = IndoorOfficeLayout(indoor_layout)
    # Real booleans only: a truthy string such as "false" would otherwise select an O2I draw.
    _require(isinstance(indoor, (bool, np.bool_)), "indoor must be a bool")
    _require(isinstance(in_car, (bool, np.bool_)), "in_car must be a bool")
    _require(not (indoor and in_car), "a UT is either indoor or in a car, not both")
    if indoor or in_car:
        _require(scenario is not Tr38901Scenario.INH_OFFICE, "O2I loss does not apply to InH (indoor base station)")
    if indoor and scenario is Tr38901Scenario.RMA:
        _require(model is O2IBuildingModel.LOW_LOSS, "only the low-loss O2I building model applies to RMa")
    if in_car:
        lo, hi = CAR_PENETRATION_FREQ_RANGE_HZ
        fc = _finite_positive(fc_hz, "fc_hz")
        _require(lo <= fc <= hi, f"car penetration loss is stated for {lo / 1e9:g}-{hi / 1e9:g} GHz")
    geometry = dict(
        h_bs_m=h_bs_m,
        h_ut_m=h_ut_m,
        avg_building_height_m=avg_building_height_m,
        street_width_m=street_width_m,
    )
    # Validate frequency, distance and heights for both LOS states the draw could pick.
    path_loss_db(scenario, fc_hz, d2d_m, los=True, **geometry)
    path_loss_db(scenario, fc_hz, d2d_m, los=False, **geometry)
    los_probability(scenario, d2d_m, h_ut_m=h_ut_m, indoor_layout=layout)
    d2d = float(d2d_m)
    d_in = 0.0
    if indoor:
        d_max = _O2I_INDOOR_DISTANCE_MAX_M[scenario]
        d_in = float(min(rng.uniform(0.0, d_max), rng.uniform(0.0, d_max)))
        d_in = min(d_in, d2d)
    p_los = los_probability(scenario, d2d - d_in, h_ut_m=h_ut_m, indoor_layout=layout)
    is_los = bool(rng.random() < p_los)
    pl = path_loss_db(scenario, fc_hz, d2d, los=is_los, **geometry)
    shadow = float(rng.normal(0.0, pl.shadow_fading_std_db))
    o2i = 0.0
    if indoor:
        mean, sigma = o2i_building_loss_db(model, fc_hz, d_in)
        o2i = mean + float(rng.normal(0.0, sigma))
    elif in_car:
        o2i = float(rng.normal(CAR_PENETRATION_MEAN_DB, CAR_PENETRATION_SIGMA_DB))
    return LargeScaleLinkSample(
        los=is_los,
        los_probability=p_los,
        basic_path_loss_db=pl.path_loss_db,
        shadow_fading_db=shadow,
        o2i_loss_db=o2i,
        indoor_distance_2d_m=d_in,
        total_path_loss_db=pl.path_loss_db + shadow + o2i,
    )
