"""SATCOM link budget: EIRP, G/T, C/N0, P.618 rain and scintillation, P.840 cloud, P.676 gas (SATCOM-S3).

Canonical home for satellite link budgets in epic #2327, slice S3 (#2349). It builds on the S1 geometry (slant
range, elevation) and reuses the canonical ITU-R pieces rather than re-deriving them:

- P.838-3 rain coefficients (general tilt and elevation), P.676 specific attenuation and the P.840 liquid-water
  coefficient K_l from ``environment/weather_atmosphere_physics``;
- the Friis cascade from ``signal/cascade_noise_figure`` for receiver noise temperature.

Differs from sar/link_budget_reference: that is a two-way monostatic radar point-return (R^4) budget; this is a
one-way communications link (R^2) with G/T, C/N0, ITU-R exceedance statistics and payload types.
Differs from radar_engineering/link_budget_blake: that is the radar range equation with a Blake coverage diagram.

Model scope (educational, synthetic):
- Link equation in dB: C/N0 = EIRP - L_fs - L_other + G/T - 10 log10(k), with k the exact SI Boltzmann
  constant (10 log10 k = -228.599 dBW/K/Hz; textbooks round it to -228.6).
- Free-space loss 20 log10(4 pi d / lambda); parabolic-aperture gain eta (pi D / lambda)^2.
- System noise temperature at the antenna terminals: antenna (sky) temperature plus the receiver cascade,
  T_e = T0 (F - 1) with T0 = 290 K. A lossy line at T0 has F = L.
- Sky noise behind an attenuating medium: T = T_m (1 - 10^(-A/10)) + T_bg 10^(-A/10).
- ITU-R P.618-13 clause 2.2.1.1 rain attenuation exceeded for p % of an average year (0.001 <= p <= 5),
  from R0.01 and the rain height h_R (P.839: h_R = h_0 + 0.36 km) supplied by the caller (no climate maps).
- ITU-R P.618-13 clause 2.4.1 tropospheric scintillation from N_wet, antenna diameter and efficiency.
- ITU-R P.840 cloud attenuation A_C = L_red K_l(f, 0 C) / sin(el) from the reduced columnar liquid water L_red.
- ITU-R P.676 Annex 2 slant-path gas attenuation from equivalent heights, using the repository's approximate
  specific attenuation. It is within 0.5 dB of the P.676-12 validation examples at 14-30 GHz, not exact.
- ITU-R P.618-13 clause 2.5 total: A_T = A_G + sqrt((A_R + A_C)^2 + A_S^2). The combination takes components
  already chosen; the exceedance-aware wrapper requires and uses A_G and A_C at 1 % when p < 1 %.
- Transparent (bent-pipe) payload: the uplink and downlink (and any C/I terms) add as 1 / (sum 1 / (C/N0)).
  Regenerative payload: the satellite decodes, so the hops do not add noise; their bit-error rates add.
  End-to-end margin: transparent against one end-to-end threshold at the common bit rate; regenerative as the
  smaller of the hop margins, each against its own threshold.

References (public):
- ITU-R P.618-13 (2017), P.838-3, P.839-4, P.840-8, P.676-12; validation examples of ITU-R Study Group 3,
  as distributed in the ITU-Rpy test data (MIT licence).
- ITU-R small-satellite workshop, Prague 2015, "Link budget" lecture (worked uplink/downlink example).
- University of Maryland ENEE 657 textbook-problem solutions (antenna gain, FSL, C/N0, C/N).
- Pratt, T., Allnutt, J., "Satellite Communications"; Maral, G., Bousquet, M., "Satellite Communications
  Systems" (link equation, transparent and regenerative payloads).

Synthetic, unclassified, educational only (IP_BOUNDARY.md): fictional links and sites, no real satellites.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from sensor_scenario_studio.environment.weather_atmosphere_physics import (
    gaseous_specific_attenuation_p676_db_per_km,
    liquid_water_attenuation_coefficient,
    rain_coefficients_p838,
)
from sensor_scenario_studio.satcom.doppler_delay import SPEED_OF_LIGHT_M_S
from sensor_scenario_studio.signal.cascade_noise_figure import RfStage, compute_rf_cascade

BOLTZMANN_J_PER_K = 1.380649e-23  # exact (SI 2019)
BOLTZMANN_DBW_PER_K_HZ = 10.0 * math.log10(BOLTZMANN_J_PER_K)  # -228.599
T0_K = 290.0  # IEEE reference temperature for noise figure
P618_EFFECTIVE_EARTH_RADIUS_KM = 8500.0
P839_RAIN_HEIGHT_OFFSET_KM = 0.36
P618_SCINTILLATION_X_CUTOFF = 7.0  # P.618-13 clause 2.4.1 step 9: no scintillation for x >= 7
P840_CLOUD_TEMPERATURE_K = 273.15  # P.840 evaluates K_l at 0 C for slant-path cloud attenuation
_HUGE_IIP3_DBM = 300.0  # linearity is not part of a noise budget; keeps the shared cascade's IIP3 finite


def _finite(**values: float) -> None:
    for name, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{name} must be a finite number")


def _positive(**values: float) -> None:
    _finite(**values)
    for name, value in values.items():
        if value <= 0.0:
            raise ValueError(f"{name} must be positive")


def _non_negative(**values: float) -> None:
    _finite(**values)
    for name, value in values.items():
        if value < 0.0:
            raise ValueError(f"{name} must be non-negative")


def _db(x: float) -> float:
    return 10.0 * math.log10(x)


def _lin(x_db: float) -> float:
    return 10.0 ** (x_db / 10.0)


# --------------------------------------------------------------------------------------------------------------
# Antennas, free-space loss and noise
# --------------------------------------------------------------------------------------------------------------


def free_space_path_loss_db(distance_m: float, frequency_hz: float) -> float:
    """20 log10(4 pi d / lambda): 92.45 + 20 log10(d_km) + 20 log10(f_GHz)."""
    _positive(distance_m=distance_m, frequency_hz=frequency_hz)
    return 20.0 * math.log10(4.0 * math.pi * distance_m * frequency_hz / SPEED_OF_LIGHT_M_S)


def parabolic_antenna_gain_dbi(diameter_m: float, frequency_hz: float, efficiency: float) -> float:
    """eta (pi D / lambda)^2 in dBi."""
    _positive(diameter_m=diameter_m, frequency_hz=frequency_hz, efficiency=efficiency)
    if efficiency > 1.0:
        raise ValueError("efficiency must be in (0, 1]")
    return _db(efficiency * (math.pi * diameter_m * frequency_hz / SPEED_OF_LIGHT_M_S) ** 2)


def noise_temperature_to_figure_db(noise_temperature_k: float) -> float:
    """F = 1 + T_e / T0, in dB."""
    _non_negative(noise_temperature_k=noise_temperature_k)
    return _db(1.0 + noise_temperature_k / T0_K)


def noise_figure_to_temperature_k(noise_figure_db: float) -> float:
    """T_e = T0 (F - 1)."""
    _non_negative(noise_figure_db=noise_figure_db)
    return T0_K * (_lin(noise_figure_db) - 1.0)


@dataclass(frozen=True)
class ReceiverStage:
    """One stage of a receive chain: gain (negative for a loss) and noise figure, both in dB.

    A passive loss of L dB at T0 is ``ReceiverStage(-L, L)``; an amplifier with noise temperature T is
    ``ReceiverStage(G, noise_temperature_to_figure_db(T))``.
    """

    gain_db: float
    noise_figure_db: float
    name: str = "stage"

    def __post_init__(self) -> None:
        _finite(gain_db=self.gain_db)
        _non_negative(noise_figure_db=self.noise_figure_db)

    @classmethod
    def passive_loss(cls, loss_db: float, name: str = "line") -> "ReceiverStage":
        _non_negative(loss_db=loss_db)
        return cls(-loss_db, loss_db, name)

    @classmethod
    def amplifier(cls, gain_db: float, noise_temperature_k: float, name: str = "amplifier") -> "ReceiverStage":
        return cls(gain_db, noise_temperature_to_figure_db(noise_temperature_k), name)


def receiver_noise_temperature_k(stages: Sequence[ReceiverStage]) -> float:
    """Input-referred noise temperature of a receive chain, via the shared Friis cascade."""
    if not stages:
        raise ValueError("stages must not be empty")
    cascade = compute_rf_cascade(
        [RfStage(st.name, st.gain_db, st.noise_figure_db, _HUGE_IIP3_DBM) for st in stages]
    )
    return noise_figure_to_temperature_k(cascade.cascade_noise_figure_db)


def system_noise_temperature_k(antenna_temperature_k: float, stages: Sequence[ReceiverStage]) -> float:
    """T_sys at the antenna terminals: antenna temperature plus the receive chain."""
    _non_negative(antenna_temperature_k=antenna_temperature_k)
    return antenna_temperature_k + receiver_noise_temperature_k(stages)


def sky_noise_temperature_k(attenuation_db: float, medium_temperature_k: float = 275.0,
                            background_temperature_k: float = 2.7) -> float:
    """Brightness temperature seen through an absorbing medium: T_m (1 - 10^(-A/10)) + T_bg 10^(-A/10)."""
    _non_negative(attenuation_db=attenuation_db, medium_temperature_k=medium_temperature_k,
                  background_temperature_k=background_temperature_k)
    t = _lin(-attenuation_db)
    return medium_temperature_k * (1.0 - t) + background_temperature_k * t


def g_over_t_db_per_k(gain_dbi: float, system_noise_temperature_k: float) -> float:
    _finite(gain_dbi=gain_dbi)
    _positive(system_noise_temperature_k=system_noise_temperature_k)
    return gain_dbi - _db(system_noise_temperature_k)


# --------------------------------------------------------------------------------------------------------------
# One hop
# --------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LinkHop:
    """One radio hop (uplink or downlink). Losses are positive dB; ``required_ebn0_db`` sets the margin."""

    eirp_dbw: float
    frequency_hz: float
    distance_m: float
    g_over_t_db_per_k: float
    noise_bandwidth_hz: float
    bit_rate_bps: float | None = None
    atmospheric_loss_db: float = 0.0
    other_losses_db: float = 0.0  # pointing, polarization, feeder, implementation
    required_ebn0_db: float | None = None

    def __post_init__(self) -> None:
        _finite(eirp_dbw=self.eirp_dbw, g_over_t_db_per_k=self.g_over_t_db_per_k)
        _positive(frequency_hz=self.frequency_hz, distance_m=self.distance_m,
                  noise_bandwidth_hz=self.noise_bandwidth_hz)
        _non_negative(atmospheric_loss_db=self.atmospheric_loss_db, other_losses_db=self.other_losses_db)
        if self.bit_rate_bps is not None:
            _positive(bit_rate_bps=self.bit_rate_bps)
        if self.required_ebn0_db is not None:
            _finite(required_ebn0_db=self.required_ebn0_db)
            if self.bit_rate_bps is None:
                raise ValueError("required_ebn0_db needs bit_rate_bps")

    @property
    def free_space_loss_db(self) -> float:
        return free_space_path_loss_db(self.distance_m, self.frequency_hz)

    @property
    def cn0_dbhz(self) -> float:
        return (self.eirp_dbw - self.free_space_loss_db - self.atmospheric_loss_db - self.other_losses_db
                + self.g_over_t_db_per_k - BOLTZMANN_DBW_PER_K_HZ)

    @property
    def cn_db(self) -> float:
        return self.cn0_dbhz - _db(self.noise_bandwidth_hz)

    @property
    def ebn0_db(self) -> float:
        if self.bit_rate_bps is None:
            raise ValueError("ebn0_db needs bit_rate_bps")
        return self.cn0_dbhz - _db(self.bit_rate_bps)

    @property
    def margin_db(self) -> float:
        if self.required_ebn0_db is None:
            raise ValueError("margin_db needs required_ebn0_db")
        return self.ebn0_db - self.required_ebn0_db


# --------------------------------------------------------------------------------------------------------------
# Transparent and regenerative payloads
# --------------------------------------------------------------------------------------------------------------


def combine_cn_db(*ratios_db: float) -> float:
    """Transparent (bent-pipe) combination: 1 / (C/N)_total = sum of 1 / (C/N)_i, for C/N, C/N0 or C/I terms.

    All terms must share the same reference (all C/N in one bandwidth, or all C/N0 per hertz).
    """
    if not ratios_db:
        raise ValueError("at least one ratio is needed")
    _finite(**{f"ratio_{k}": r for k, r in enumerate(ratios_db)})
    return -_db(sum(_lin(-r) for r in ratios_db))


def bpsk_bit_error_rate(ebn0_db: float) -> float:
    """Coherent BPSK or Gray-coded QPSK on AWGN: Pb = Q(sqrt(2 Eb/N0)) = erfc(sqrt(Eb/N0)) / 2."""
    _finite(ebn0_db=ebn0_db)
    return 0.5 * math.erfc(math.sqrt(_lin(ebn0_db)))


def regenerative_bit_error_rate(uplink_ebn0_db: float, downlink_ebn0_db: float) -> float:
    """End-to-end BER when the satellite decodes and re-modulates (BPSK/QPSK per hop).

    A bit arrives wrong if exactly one hop flips it: Pb = pu (1 - pd) + pd (1 - pu).
    """
    pu = bpsk_bit_error_rate(uplink_ebn0_db)
    pd = bpsk_bit_error_rate(downlink_ebn0_db)
    return pu * (1.0 - pd) + pd * (1.0 - pu)


def transparent_bit_error_rate(uplink_ebn0_db: float, downlink_ebn0_db: float) -> float:
    """End-to-end BER through a bent pipe: the hops' noise adds before demodulation on the ground."""
    return bpsk_bit_error_rate(combine_cn_db(uplink_ebn0_db, downlink_ebn0_db))


@dataclass(frozen=True)
class EndToEndBudget:
    """Uplink and downlink through one payload type, with an end-to-end Eb/N0 and margin contract.

    - **Transparent:** the ground receiver demodulates once, so the hops' noise (and any C/IM) adds first.
      Both hops must carry the same ``bit_rate_bps``. ``ebn0_db`` is the combined C/N0 at that rate, and
      ``margin_db`` is measured against the budget's own ``required_ebn0_db``, the end-to-end threshold. The
      hops' individual thresholds are not used, because each hop alone clearing its threshold does not mean
      the combination does.
    - **Regenerative:** each hop is demodulated against its own rate and threshold, so ``margin_db`` is the
      smaller of the two hop margins (both hops need ``required_ebn0_db``), and ``limiting_hop`` names it.
      There is no single end-to-end Eb/N0; ``ebn0_db`` raises. A budget-level threshold is refused.
    """

    uplink: LinkHop
    downlink: LinkHop
    payload: str = "transparent"  # or "regenerative"
    intermodulation_cn0_dbhz: float | None = None  # transparent only: transponder C/IM as C/N0
    required_ebn0_db: float | None = None  # transparent only: the end-to-end threshold

    def __post_init__(self) -> None:
        if self.payload not in ("transparent", "regenerative"):
            raise ValueError("payload must be 'transparent' or 'regenerative'")
        if self.intermodulation_cn0_dbhz is not None:
            _finite(intermodulation_cn0_dbhz=self.intermodulation_cn0_dbhz)
            if self.payload != "transparent":
                raise ValueError("intermodulation applies to a transparent transponder")
        if self.required_ebn0_db is not None:
            _finite(required_ebn0_db=self.required_ebn0_db)
            if self.payload != "transparent":
                raise ValueError("a regenerative budget uses each hop's required_ebn0_db, not a transparent "
                                 "end-to-end threshold")

    def _common_rate(self) -> float:
        rate = self.downlink.bit_rate_bps
        if rate is None or self.uplink.bit_rate_bps != rate:
            raise ValueError("both hops need the same bit_rate_bps")
        return rate

    @property
    def cn0_dbhz(self) -> float:
        """Transparent: the combined C/N0. Regenerative: the lower hop C/N0 (which need not be the hop with the
        smaller margin when the hops have different rates or thresholds; see ``limiting_hop``)."""
        if self.payload == "regenerative":
            return min(self.uplink.cn0_dbhz, self.downlink.cn0_dbhz)
        terms = [self.uplink.cn0_dbhz, self.downlink.cn0_dbhz]
        if self.intermodulation_cn0_dbhz is not None:
            terms.append(self.intermodulation_cn0_dbhz)
        return combine_cn_db(*terms)

    @property
    def ebn0_db(self) -> float:
        """Transparent only: end-to-end Eb/N0 = combined C/N0 - 10 log10(common bit rate)."""
        if self.payload == "regenerative":
            raise ValueError("a regenerative payload has no single end-to-end Eb/N0; use each hop's ebn0_db")
        return self.cn0_dbhz - _db(self._common_rate())

    @property
    def margin_db(self) -> float:
        """Transparent: ebn0_db - required_ebn0_db. Regenerative: the smaller hop margin."""
        if self.payload == "regenerative":
            return min(self.uplink.margin_db, self.downlink.margin_db)
        if self.required_ebn0_db is None:
            raise ValueError("margin_db needs the end-to-end required_ebn0_db")
        return self.ebn0_db - self.required_ebn0_db

    @property
    def limiting_hop(self) -> str:
        """Regenerative only: 'uplink' or 'downlink', whichever has the smaller margin (uplink on a tie)."""
        if self.payload != "regenerative":
            raise ValueError("limiting_hop applies to a regenerative payload; a transparent one is combined")
        return "uplink" if self.uplink.margin_db <= self.downlink.margin_db else "downlink"

    @property
    def bit_error_rate(self) -> float:
        """BPSK/QPSK end-to-end BER at the common bit rate (both hops carry the same bits)."""
        rate = self._common_rate()
        up = self.uplink.cn0_dbhz - _db(rate)
        down = self.downlink.cn0_dbhz - _db(rate)
        if self.payload == "regenerative":
            return regenerative_bit_error_rate(up, down)
        if self.intermodulation_cn0_dbhz is not None:
            down = combine_cn_db(down, self.intermodulation_cn0_dbhz - _db(rate))
        return transparent_bit_error_rate(up, down)


# --------------------------------------------------------------------------------------------------------------
# ITU-R propagation
# --------------------------------------------------------------------------------------------------------------


def rain_height_km(zero_degree_isotherm_km: float) -> float:
    """ITU-R P.839-4: mean annual rain height h_R = h_0 + 0.36 km (h_0 from P.839 maps, supplied)."""
    _finite(zero_degree_isotherm_km=zero_degree_isotherm_km)
    return zero_degree_isotherm_km + P839_RAIN_HEIGHT_OFFSET_KM


@dataclass(frozen=True)
class RainAttenuation:
    """P.618-13 clause 2.2.1.1 result with its intermediate quantities (lengths in km, attenuation in dB)."""

    attenuation_db: float
    attenuation_001_db: float
    slant_length_km: float
    horizontal_projection_km: float
    specific_attenuation_db_per_km: float
    horizontal_reduction_factor: float
    vertical_adjustment_factor: float
    effective_path_length_km: float


def p618_rain_attenuation(
    frequency_hz: float,
    elevation_deg: float,
    latitude_deg: float,
    rain_rate_001_mm_h: float,
    rain_height_km_: float,
    station_height_km: float,
    exceedance_pct: float,
    tilt_deg: float = 45.0,
) -> RainAttenuation:
    """Rain attenuation exceeded for ``exceedance_pct`` % of an average year, ITU-R P.618-13 clause 2.2.1.1.

    Inputs come from the caller (no climate maps): R0.01 (P.837), the rain height (P.839, see
    :func:`rain_height_km`) and the station height above mean sea level. ``tilt_deg`` is the polarization tilt
    from the horizontal (45 for circular). Valid for 1-55 GHz and 0.001 % <= p <= 5 %.
    """
    _finite(elevation_deg=elevation_deg, latitude_deg=latitude_deg, rain_rate_001_mm_h=rain_rate_001_mm_h,
            rain_height_km_=rain_height_km_, station_height_km=station_height_km, exceedance_pct=exceedance_pct,
            tilt_deg=tilt_deg)
    _positive(frequency_hz=frequency_hz)
    f = frequency_hz / 1e9
    if not 1.0 <= f <= 55.0:
        raise ValueError("P.618 rain attenuation is stated for 1-55 GHz")
    if not 0.0 < elevation_deg <= 90.0:
        raise ValueError("elevation_deg must be in (0, 90]")
    if not -90.0 <= latitude_deg <= 90.0:
        raise ValueError("latitude_deg must be in [-90, 90]")
    if not 0.001 <= exceedance_pct <= 5.0:
        raise ValueError("exceedance_pct must be in [0.001, 5] %")
    if rain_rate_001_mm_h < 0.0:
        raise ValueError("rain_rate_001_mm_h must be non-negative")

    dh = rain_height_km_ - station_height_km
    if dh <= 0.0 or rain_rate_001_mm_h == 0.0:  # step 2 and step 4: no rain path
        return RainAttenuation(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0)
    th = math.radians(elevation_deg)
    sin_t, cos_t = math.sin(th), math.cos(th)
    if elevation_deg >= 5.0:
        ls = dh / sin_t
    else:
        ls = 2.0 * dh / (math.sqrt(sin_t**2 + 2.0 * dh / P618_EFFECTIVE_EARTH_RADIUS_KM) + sin_t)
    lg = ls * cos_t
    k, alpha = rain_coefficients_p838(frequency_hz, elevation_deg, tilt_deg)
    gamma = k * rain_rate_001_mm_h**alpha
    r001 = 1.0 / (1.0 + 0.78 * math.sqrt(lg * gamma / f) - 0.38 * (1.0 - math.exp(-2.0 * lg)))
    zeta = math.degrees(math.atan2(dh, lg * r001))
    lr = lg * r001 / cos_t if zeta > elevation_deg else dh / sin_t
    chi = 36.0 - abs(latitude_deg) if abs(latitude_deg) < 36.0 else 0.0
    v001 = 1.0 / (1.0 + math.sqrt(sin_t) * (
        31.0 * (1.0 - math.exp(-elevation_deg / (1.0 + chi))) * math.sqrt(lr * gamma) / f**2 - 0.45))
    le = lr * v001
    a001 = gamma * le
    p = exceedance_pct
    if p >= 1.0 or abs(latitude_deg) >= 36.0:
        beta = 0.0
    elif elevation_deg >= 25.0:
        beta = -0.005 * (abs(latitude_deg) - 36.0)
    else:
        beta = -0.005 * (abs(latitude_deg) - 36.0) + 1.8 - 4.25 * sin_t
    exponent = 0.655 + 0.033 * math.log(p) - 0.045 * math.log(a001) - beta * (1.0 - p) * sin_t
    ap = a001 * (p / 0.01) ** (-exponent)
    return RainAttenuation(ap, a001, ls, lg, gamma, r001, v001, le)


def p618_scintillation_db(
    frequency_hz: float,
    elevation_deg: float,
    exceedance_pct: float,
    antenna_diameter_m: float,
    antenna_efficiency: float,
    wet_refractivity: float,
) -> float:
    """Tropospheric scintillation fade depth exceeded for p % of the time, ITU-R P.618-13 clause 2.4.1.

    ``wet_refractivity`` is N_wet (P.453, supplied). The Recommendation states 5 deg <= el <= 90 deg and
    0.01 % < p <= 50 %; the ITU-R Study Group 3 validation examples also evaluate it at p = 0.001 % (for the
    clause 2.5 total) and up to 55 GHz, so this function accepts 0.001 % <= p <= 50 % and 1-55 GHz.
    """
    _positive(frequency_hz=frequency_hz, antenna_diameter_m=antenna_diameter_m,
              antenna_efficiency=antenna_efficiency)
    _non_negative(wet_refractivity=wet_refractivity)
    _finite(elevation_deg=elevation_deg, exceedance_pct=exceedance_pct)
    f = frequency_hz / 1e9
    if not 1.0 <= f <= 55.0:
        raise ValueError("scintillation is evaluated for 1-55 GHz")
    if not 5.0 <= elevation_deg <= 90.0:
        raise ValueError("elevation_deg must be in [5, 90] for P.618 scintillation")
    if not 0.001 <= exceedance_pct <= 50.0:
        raise ValueError("exceedance_pct must be in [0.001, 50] %")
    if antenna_efficiency > 1.0:
        raise ValueError("antenna_efficiency must be in (0, 1]")
    sin_t = math.sin(math.radians(elevation_deg))
    sigma_ref = 3.6e-3 + 1.0e-4 * wet_refractivity
    turbulent_length_m = 2.0 * 1000.0 / (math.sqrt(sin_t**2 + 2.35e-4) + sin_t)
    d_eff = math.sqrt(antenna_efficiency) * antenna_diameter_m
    x = 1.22 * d_eff**2 * f / turbulent_length_m
    if x >= P618_SCINTILLATION_X_CUTOFF:
        # P.618-13 step 9: "if the argument of the square root is negative (i.e. when x >= 7.0)" the fade depth
        # is zero. The rounded coefficients cross zero just above 7 (the argument is +6e-6 at x = 7), so the
        # stated cutoff is applied directly rather than relying on the sign of a near-cancelling difference.
        return 0.0
    g_arg = 3.86 * (x * x + 1.0) ** (11.0 / 12.0) * math.sin(11.0 / 6.0 * math.atan(1.0 / x)) - 7.08 * x ** (5.0 / 6.0)
    if g_arg <= 0.0:  # cannot occur for x < 7; kept as a guard
        return 0.0
    sigma = sigma_ref * f ** (7.0 / 12.0) * math.sqrt(g_arg) / sin_t**1.2
    lp = math.log10(exceedance_pct)
    return (-0.061 * lp**3 + 0.072 * lp**2 - 1.71 * lp + 3.0) * sigma


def p840_cloud_attenuation_db(frequency_hz: float, elevation_deg: float, reduced_liquid_kg_m2: float) -> float:
    """ITU-R P.840 slant-path cloud attenuation L_red K_l(f, 0 C) / sin(el), for el >= 5 deg.

    ``reduced_liquid_kg_m2`` is the reduced columnar liquid water content exceeded for the wanted time
    percentage (P.840 maps, supplied). K_l comes from the canonical double-Debye coefficient.
    """
    _positive(frequency_hz=frequency_hz)
    _non_negative(reduced_liquid_kg_m2=reduced_liquid_kg_m2)
    _finite(elevation_deg=elevation_deg)
    if not 5.0 <= elevation_deg <= 90.0:
        raise ValueError("elevation_deg must be in [5, 90] for P.840 slant-path cloud attenuation")
    k_l = float(liquid_water_attenuation_coefficient(frequency_hz, P840_CLOUD_TEMPERATURE_K))
    return reduced_liquid_kg_m2 * k_l / math.sin(math.radians(elevation_deg))


def p676_slant_gas_attenuation_db(
    frequency_hz: float,
    elevation_deg: float,
    pressure_hpa: float,
    temperature_k: float,
    water_vapour_g_m3: float,
) -> float:
    """Slant-path oxygen plus water-vapour attenuation from P.676 Annex 2 equivalent heights (approximate).

    A = (gamma_o h_o + gamma_w h_w) / sin(el), with the surface specific attenuations from the canonical
    (approximate) P.676 fit and the Annex 2 equivalent heights. Valid for 5-90 deg and 1-350 GHz; within 0.5 dB
    of the P.676-12 validation examples at 14-30 GHz (it is not the line-by-line Annex 1 model).
    """
    _positive(frequency_hz=frequency_hz, pressure_hpa=pressure_hpa, temperature_k=temperature_k)
    _non_negative(water_vapour_g_m3=water_vapour_g_m3)
    _finite(elevation_deg=elevation_deg)
    if not 5.0 <= elevation_deg <= 90.0:
        raise ValueError("elevation_deg must be in [5, 90] for the equivalent-height method")
    f = frequency_hz / 1e9
    if not 1.0 <= f <= 350.0:
        raise ValueError("frequency_hz must be in [1, 350] GHz")
    rp = pressure_hpa / 1013.25
    gamma_o = float(gaseous_specific_attenuation_p676_db_per_km(frequency_hz, pressure_hpa, temperature_k, 0.0))
    gamma_w = float(gaseous_specific_attenuation_p676_db_per_km(
        frequency_hz, pressure_hpa, temperature_k, water_vapour_g_m3)) - gamma_o
    t1 = 4.64 / (1.0 + 0.066 * rp**-2.3) * math.exp(-(((f - 59.7) / (2.87 + 12.4 * math.exp(-7.9 * rp))) ** 2))
    t2 = 0.14 * math.exp(2.12 * rp) / ((f - 118.75) ** 2 + 0.031 * math.exp(2.2 * rp))
    t3 = (0.0114 / (1.0 + 0.14 * rp**-2.6) * f * (-0.0247 + 0.0001 * f + 1.61e-6 * f * f)
          / (1.0 - 0.0169 * f + 4.1e-5 * f * f + 3.2e-7 * f**3))
    h_o = 6.1 / (1.0 + 0.17 * rp**-1.1) * (1.0 + t1 + t2 + t3)
    sw = 1.013 / (1.0 + math.exp(-8.6 * (rp - 0.57)))
    h_w = 1.66 * (1.0 + 1.39 * sw / ((f - 22.235) ** 2 + 2.56 * sw) + 3.37 * sw / ((f - 183.31) ** 2 + 4.69 * sw)
                  + 1.58 * sw / ((f - 325.1) ** 2 + 2.89 * sw))
    return (gamma_o * h_o + gamma_w * h_w) / math.sin(math.radians(elevation_deg))


def p618_total_attenuation_db(gas_db: float, rain_db: float, cloud_db: float, scintillation_db: float) -> float:
    """ITU-R P.618-13 clause 2.5 combination only: A_T = A_G + sqrt((A_R + A_C)^2 + A_S^2).

    This combines four components the caller has already chosen; it does not select them by exceedance. For
    p < 1 % the gas and cloud terms must be their 1 % values (P.618 eqs. 64-65). Use
    :func:`p618_total_attenuation_at_exceedance_db` to have that selection made and checked.
    """
    _non_negative(gas_db=gas_db, rain_db=rain_db, cloud_db=cloud_db, scintillation_db=scintillation_db)
    return gas_db + math.hypot(rain_db + cloud_db, scintillation_db)


def p618_total_attenuation_at_exceedance_db(
    exceedance_pct: float,
    gas_db: float,
    rain_db: float,
    cloud_db: float,
    scintillation_db: float,
    gas_1pct_db: float | None = None,
    cloud_1pct_db: float | None = None,
) -> float:
    """Total attenuation exceeded for p % of the time, with the P.618-13 clause 2.5 selection rule.

    Rain and scintillation are always at p. Gas and cloud are at p for p >= 1 %; for p < 1 % (eqs. 64-65)
    ``gas_1pct_db`` and ``cloud_1pct_db`` are required and used in place of the values at p. The clause applies
    for 0.001 % <= p <= 50 %.
    """
    _finite(exceedance_pct=exceedance_pct)
    if not 0.001 <= exceedance_pct <= 50.0:
        raise ValueError("exceedance_pct must be in [0.001, 50] %")
    if exceedance_pct < 1.0:
        if gas_1pct_db is None or cloud_1pct_db is None:
            raise ValueError("for exceedance_pct < 1 %, gas_1pct_db and cloud_1pct_db are required")
        _non_negative(gas_1pct_db=gas_1pct_db, cloud_1pct_db=cloud_1pct_db)
        gas_db, cloud_db = gas_1pct_db, cloud_1pct_db
    return p618_total_attenuation_db(gas_db, rain_db, cloud_db, scintillation_db)
