"""COMMS-C2 (#2384): 3GPP TR 38.901 TDL small-scale fading: TDL-A to TDL-E, delay scaling, Doppler and K.

Educational reference implementation of the published TR 38.901 (V17.0.0) section 7.7 tapped-delay-line models:

- the tap tables of TDL-A, TDL-B and TDL-C (NLOS) and TDL-D and TDL-E (LOS), Tables 7.7.2-1 to 7.7.2-5;
- delay scaling to a wanted RMS delay spread, Eq. 7.7-1, with the Table 7.7.3-1 example values;
- the section 7.7.6 change of K-factor for the LOS models, with the delays re-normalized afterwards;
- seeded, time-varying tap gains: every tap has a classical (Jakes) Doppler spectrum with maximum shift f_D, and
  the Ricean first tap of TDL-D and TDL-E adds its LOS component at f_S = 0.7 f_D (section 7.7.2);
- the channel frequency response over at most the 2 GHz bandwidth the TDL models are defined for.

The diffuse part of each tap is a sum of ``n_sinusoids`` complex sinusoids with stratified random arrival angles
(one angle drawn uniformly inside each of n equal sectors of the circle) and independent complex Gaussian weights
of variance 1/n. At any instant it is exactly unit-power complex Gaussian, so a Rayleigh tap's amplitude is
exactly Rayleigh and a Ricean tap's exactly Rice, for any n; its ensemble autocorrelation is exactly
J0(2 pi f_D tau). (Equal-amplitude sinusoids would leave E|g|^4 = 2 - 1/n, a slightly too steady envelope that a
moment K-estimator reads as K of about 0.2 at n = 32.) Each tap and each realization has its own angles and
weights, so the taps are uncorrelated.

These are ensemble properties, over the random angles and weights. One finite realization is a sum of n discrete
spectral lines at f_D cos(alpha_i), not a continuous Jakes spectrum, and its time-averaged autocorrelation is
sum_i |w_i|^2 exp(j 2 pi f_D cos(alpha_i) tau), which only tends to J0 as n grows. ``draw_tdl_realization``
keeps one realization's angles, weights and LOS phases, so the same channel can be evaluated over successive
time windows; each call of ``tdl_tap_gains`` draws a new channel.

Units: delays in seconds, frequencies in Hz. Inputs outside the stated ranges raise ``ValueError`` (fail closed),
and every input is checked before the first random draw, so a rejected call leaves the generator untouched.

Not modelled: the CDL models, clustered fast fading (section 7.5), spatial consistency, the section 7.7.5
correlation-matrix MIMO extension, and passing a waveform through the channel (COMMS-C3 uses the tap gains and the
frequency response returned here).

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): fictional links, no operator parameters, no claim
of real network performance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
import numbers

import numpy as np


SPEED_OF_LIGHT_M_S = 299_792_458.0  # exact (SI); lambda_0 = c / f_c in f_D = v / lambda_0
TDL_CARRIER_RANGE_HZ = (0.5e9, 100.0e9)  # section 7.7.2: defined for 0.5-100 GHz
TDL_MAX_BANDWIDTH_HZ = 2.0e9  # section 7.7.2: maximum bandwidth 2 GHz
LOS_DOPPLER_FRACTION = 0.7  # section 7.7.2: the Ricean tap's extra Doppler peak is at f_S = 0.7 f_D
MIN_SINUSOIDS = 8
MAX_SINUSOIDS = 4096  # keeps one sinusoid row below the intermediate block bound
# Accepted K_desired for the section 7.7.6 change: wide enough for the Table 7.5-6 K-factor distributions
# (means 7-9 dB, standard deviations up to 8 dB) and the published K1 values, narrow enough to keep every power
# finite.
K_FACTOR_RANGE_DB = (-30.0, 50.0)
# Accepted DS_desired: 1 ps to 10 us. Tables 7.7.3-1 (10-1000 ns) and 7.7.3-2 (about 16-1150 ns) sit well inside,
# and the bounds keep every scaled delay, its square and every phase 2 pi f tau representable.
DELAY_SPREAD_RANGE_S = (1e-12, 1e-5)
# Representable bounds for a hand-built profile: tap delays up to 1 s, and a total power that can be squared
# without overflow or underflow.
MAX_TAP_DELAY_S = 1.0
TOTAL_POWER_RANGE = (1e-150, 1e150)
# Table 7.7.3-1 example scaling parameters (DS_desired).
EXAMPLE_DELAY_SPREADS_S = {
    "very_short": 10e-9,
    "short": 30e-9,
    "nominal": 100e-9,
    "long": 300e-9,
    "very_long": 1000e-9,
}
# Hard bound on the sinusoid phasor block itself (realizations x sinusoids x times; 64 MB of complex values) held
# at once while evaluating gains. Blocks are cut over both realizations and times, so the bound holds for any
# request (n_sinusoids <= the bound). The float and complex temporaries that build a block make the peak about
# 2.5 times the block.
_GAIN_CHUNK_ELEMENTS = 4_000_000
# Pre-flight guard on the returned gains (realizations x taps x times; 16 bytes each, 1.6 GB at the limit) and on a
# realization's stored draws (realizations x taps x sinusoids; an angle and a weight, 24 bytes each, 2.4 GB at the
# limit). Larger requests are refused before any draw or allocation; split them over calls of
# ``TdlChannelRealization.tap_gains`` instead.
MAX_GAIN_ELEMENTS = 100_000_000


class TdlProfile(str, Enum):
    """TR 38.901 TDL models, Tables 7.7.2-1 to 7.7.2-5."""

    TDL_A = "TDL-A"
    TDL_B = "TDL-B"
    TDL_C = "TDL-C"
    TDL_D = "TDL-D"
    TDL_E = "TDL-E"


# Rows as published: (normalized delay, power in dB). For TDL-D and TDL-E the first row is the LOS path and the
# second the Rayleigh part of the same (zero-delay) first tap.
_TABLES: dict[TdlProfile, tuple[tuple[float, float], ...]] = {
    TdlProfile.TDL_A: (
        (0.0000, -13.4), (0.3819, 0.0), (0.4025, -2.2), (0.5868, -4.0), (0.4610, -6.0), (0.5375, -8.2),
        (0.6708, -9.9), (0.5750, -10.5), (0.7618, -7.5), (1.5375, -15.9), (1.8978, -6.6), (2.2242, -16.7),
        (2.1718, -12.4), (2.4942, -15.2), (2.5119, -10.8), (3.0582, -11.3), (4.0810, -12.7), (4.4579, -16.2),
        (4.5695, -18.3), (4.7966, -18.9), (5.0066, -16.6), (5.3043, -19.9), (9.6586, -29.7),
    ),
    TdlProfile.TDL_B: (
        (0.0000, 0.0), (0.1072, -2.2), (0.2155, -4.0), (0.2095, -3.2), (0.2870, -9.8), (0.2986, -1.2),
        (0.3752, -3.4), (0.5055, -5.2), (0.3681, -7.6), (0.3697, -3.0), (0.5700, -8.9), (0.5283, -9.0),
        (1.1021, -4.8), (1.2756, -5.7), (1.5474, -7.5), (1.7842, -1.9), (2.0169, -7.6), (2.8294, -12.2),
        (3.0219, -9.8), (3.6187, -11.4), (4.1067, -14.9), (4.2790, -9.2), (4.7834, -11.3),
    ),
    TdlProfile.TDL_C: (
        (0.0000, -4.4), (0.2099, -1.2), (0.2219, -3.5), (0.2329, -5.2), (0.2176, -2.5), (0.6366, 0.0),
        (0.6448, -2.2), (0.6560, -3.9), (0.6584, -7.4), (0.7935, -7.1), (0.8213, -10.7), (0.9336, -11.1),
        (1.2285, -5.1), (1.3083, -6.8), (2.1704, -8.7), (2.7105, -13.2), (4.2589, -13.9), (4.6003, -13.9),
        (5.4902, -15.8), (5.6077, -17.1), (6.3065, -16.0), (6.6374, -15.7), (7.0427, -21.6), (8.6523, -22.8),
    ),
    TdlProfile.TDL_D: (
        (0.0, -0.2), (0.0, -13.5), (0.035, -18.8), (0.612, -21.0), (1.363, -22.8), (1.405, -17.9),
        (1.804, -20.1), (2.596, -21.9), (1.775, -22.9), (4.042, -27.8), (7.937, -23.6), (9.424, -24.8),
        (9.708, -30.0), (12.525, -27.7),
    ),
    TdlProfile.TDL_E: (
        (0.0, -0.03), (0.0, -22.03), (0.5133, -15.8), (0.5440, -18.1), (0.5630, -19.8), (0.5440, -22.9),
        (0.7112, -22.4), (1.9092, -18.6), (1.9293, -20.8), (1.9589, -22.6), (2.6426, -22.3), (3.7136, -25.6),
        (5.4524, -20.2), (12.0034, -29.8), (20.6519, -29.2),
    ),
}
_LOS_PROFILES = frozenset({TdlProfile.TDL_D, TdlProfile.TDL_E})
# Published first-tap K-factors K1 (the notes under Tables 7.7.2-4 and 7.7.2-5).
PUBLISHED_FIRST_TAP_K_DB = {TdlProfile.TDL_D: 13.3, TdlProfile.TDL_E: 22.0}


@dataclass(frozen=True)
class TdlPowerDelayProfile:
    """Taps of one scaled TDL model. The first tap of TDL-D and TDL-E merges its LOS and Rayleigh rows.

    ``mean_powers`` are linear and include both parts of a Ricean tap; ``k_factors`` are linear Ricean K-factors
    per tap (0 for a Rayleigh tap). ``delay_spread_s`` is the wanted DS the delays were scaled by.
    """

    profile: TdlProfile
    delay_spread_s: float
    delays_s: tuple[float, ...]
    mean_powers: tuple[float, ...]
    k_factors: tuple[float, ...]
    # Eq. 7.7.6-2: LOS power over the summed Rayleigh powers; nan for NLOS models. Derived metadata, left out of
    # equality and hashing (nan never equals itself, so identical NLOS profiles would otherwise compare unequal).
    model_k_factor_db: float = field(compare=False)

    def __post_init__(self) -> None:
        # A hand-built profile is checked here, and its sequences are stored as tuples of floats, so the profile
        # stays immutable and hashable and the generator never sees malformed taps.
        _require(isinstance(self.profile, TdlProfile), "profile must be a TdlProfile")
        ds = _real_scalar(self.delay_spread_s, "delay_spread_s")
        lo, hi = DELAY_SPREAD_RANGE_S
        _require(lo <= ds <= hi, f"delay_spread_s must be within {lo:g} to {hi:g} s")
        delays = _real_tuple(self.delays_s, "delays_s")
        powers = _real_tuple(self.mean_powers, "mean_powers")
        ks = _real_tuple(self.k_factors, "k_factors")
        n = len(delays)
        _require(n >= 1, "a profile needs at least one tap")
        _require(len(powers) == n and len(ks) == n, "delays_s, mean_powers and k_factors must have the same length")
        _require(
            all(0.0 <= d <= MAX_TAP_DELAY_S for d in delays), f"delays_s must be within 0 to {MAX_TAP_DELAY_S:g} s"
        )
        _require(all(p >= 0.0 for p in powers), "mean_powers must be >= 0")
        with np.errstate(over="ignore"):
            total = float(np.sum(powers))  # inf when the sum overflows, which the range check then refuses
        p_lo, p_hi = TOTAL_POWER_RANGE
        _require(p_lo <= total <= p_hi, f"total power must be within {p_lo:g} to {p_hi:g}")
        _require(all(k >= 0.0 for k in ks), "k_factors must be >= 0")
        model_k = self.model_k_factor_db
        _require(
            isinstance(model_k, numbers.Real) and not isinstance(model_k, (bool, np.bool_)),
            "model_k_factor_db must be a real number",
        )
        model_k = float(model_k)
        _require(math.isnan(model_k) or math.isfinite(model_k), "model_k_factor_db must be finite or nan")
        for name, value in (
            ("delay_spread_s", ds),
            ("delays_s", delays),
            ("mean_powers", powers),
            ("k_factors", ks),
            ("model_k_factor_db", model_k),
        ):
            object.__setattr__(self, name, value)

    @property
    def n_taps(self) -> int:
        return len(self.delays_s)

    @property
    def total_power(self) -> float:
        return float(sum(self.mean_powers))

    @property
    def mean_delay_s(self) -> float:
        p = np.asarray(self.mean_powers)
        return float(np.dot(p, self.delays_s) / p.sum())

    @property
    def rms_delay_spread_s(self) -> float:
        """Power-weighted RMS delay spread of the taps (the LOS power counts at its tap's delay)."""
        p = np.asarray(self.mean_powers)
        tau = np.asarray(self.delays_s)
        mean = float(np.dot(p, tau) / p.sum())
        return float(math.sqrt(max(float(np.dot(p, tau**2) / p.sum()) - mean**2, 0.0)))

    def frequency_correlation(self, frequency_offsets_hz) -> np.ndarray:
        """Ensemble frequency correlation E[H(f + df) H*(f)] / E|H|^2: the Fourier transform of the profile."""
        df = _finite_array("frequency_offsets_hz", frequency_offsets_hz)
        p = np.asarray(self.mean_powers)
        tau = np.asarray(self.delays_s)
        return np.exp(-2j * np.pi * np.multiply.outer(df, tau)) @ p / p.sum()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _real_scalar(value, name: str, *, positive: bool = False, non_negative: bool = False) -> float:
    """A finite real number: bools, strings, None and complex values are refused with ValueError."""
    _require(
        isinstance(value, numbers.Real) and not isinstance(value, (bool, np.bool_)),
        f"{name} must be a real number",
    )
    value = float(value)
    _require(math.isfinite(value), f"{name} must be finite")
    if positive:
        _require(value > 0.0, f"{name} must be positive")
    if non_negative:
        _require(value >= 0.0, f"{name} must be non-negative")
    return value


def _real_tuple(values, name: str) -> tuple[float, ...]:
    """A tuple of finite real floats from a tuple, list or 1-D array; bools, strings and complex values refused."""
    _require(
        isinstance(values, (tuple, list)) or (isinstance(values, np.ndarray) and values.ndim == 1),
        f"{name} must be a tuple, list or 1-D array",
    )
    return tuple(_real_scalar(v, name) for v in values)


def _finite_positive(value, name: str) -> float:
    return _real_scalar(value, name, positive=True)


def _finite_array(name: str, values) -> np.ndarray:
    arr = np.asarray(values)
    _require(arr.ndim == 1 and arr.size >= 1, f"{name} must be a non-empty 1-D array")
    _require(arr.dtype.kind in "iuf", f"{name} must be real numbers")
    arr = arr.astype(float)
    _require(bool(np.all(np.isfinite(arr))), f"{name} must be finite")
    return arr


def _positive_int(value, name: str, minimum: int) -> int:
    _require(
        isinstance(value, (int, np.integer)) and not isinstance(value, (bool, np.bool_)),
        f"{name} must be an int",
    )
    _require(int(value) >= minimum, f"{name} must be at least {minimum}")
    return int(value)


def tdl_table(profile: TdlProfile | str) -> tuple[tuple[float, float], ...]:
    """The published rows (normalized delay, power dB). TDL-D and TDL-E list the LOS row first."""
    return _TABLES[TdlProfile(profile)]


def model_k_factor_db(profile: TdlProfile | str) -> float:
    """Eq. 7.7.6-2: K_model = P_1,LOS - 10 log10(sum of the Rayleigh tap powers), in dB. LOS models only."""
    profile = TdlProfile(profile)
    _require(profile in _LOS_PROFILES, f"{profile.value} has no LOS path (K-factor applies to TDL-D and TDL-E)")
    rows = _TABLES[profile]
    rayleigh = sum(10.0 ** (p / 10.0) for _, p in rows[1:])
    return rows[0][1] - 10.0 * math.log10(rayleigh)


def max_doppler_hz(speed_m_s: float, carrier_hz: float) -> float:
    """f_D = v / lambda_0 = v f_c / c for a UT speed v and a carrier in the TDL range (0.5-100 GHz)."""
    v = _real_scalar(speed_m_s, "speed_m_s", non_negative=True)
    fc = _finite_positive(carrier_hz, "carrier_hz")
    lo, hi = TDL_CARRIER_RANGE_HZ
    _require(lo <= fc <= hi, f"TDL models are defined for {lo / 1e9:g}-{hi / 1e9:g} GHz")
    return v * fc / SPEED_OF_LIGHT_M_S


def tdl_power_delay_profile(
    profile: TdlProfile | str,
    delay_spread_s: float,
    *,
    k_factor_db: float | None = None,
    normalize_power: bool = True,
) -> TdlPowerDelayProfile:
    """Scale a TDL model to a wanted RMS delay spread (Eq. 7.7-1), optionally changing its K-factor (7.7.6).

    Without ``k_factor_db`` the delays are exactly the table's normalized delays times ``delay_spread_s``, so
    the RMS spread is the table's own spread times DS: 1 for TDL-A, B, C and E to within 0.05%, and 0.994 for
    the published TDL-D table. With ``k_factor_db`` (TDL-D and TDL-E only) the Rayleigh tap powers become
    P_n - K_desired + K_model (Eq. 7.7.6-1), so the model K-factor (Eq. 7.7.6-2) becomes K_desired, and the delays
    are divided by the new RMS spread before scaling, as the two re-normalization steps of 7.7.6 require.
    ``normalize_power`` scales the mean tap powers to sum to 1 (the tables themselves do not).
    """
    profile = TdlProfile(profile)
    ds = _finite_positive(delay_spread_s, "delay_spread_s")
    lo, hi = DELAY_SPREAD_RANGE_S
    _require(lo <= ds <= hi, f"delay_spread_s must be within {lo:g} to {hi:g} s")
    _require(isinstance(normalize_power, (bool, np.bool_)), "normalize_power must be a bool")
    rows = _TABLES[profile]
    is_los = profile in _LOS_PROFILES
    delays = np.array([d for d, _ in rows], dtype=float)
    powers_db = np.array([p for _, p in rows], dtype=float)
    k_model = model_k_factor_db(profile) if is_los else math.nan
    renormalize = False
    if k_factor_db is not None:
        _require(is_los, f"{profile.value} has no LOS path (K-factor applies to TDL-D and TDL-E)")
        k_desired = _real_scalar(k_factor_db, "k_factor_db")
        lo, hi = K_FACTOR_RANGE_DB
        _require(lo <= k_desired <= hi, f"k_factor_db must be within {lo:g} to {hi:g} dB")
        powers_db[1:] = powers_db[1:] - k_desired + k_model
        k_model = k_desired
        renormalize = True
    powers = 10.0 ** (powers_db / 10.0)
    if is_los:
        # Merge the LOS row and the Rayleigh row of the zero-delay first tap into one Ricean tap.
        first_k = powers[0] / powers[1]
        tap_powers = np.concatenate(([powers[0] + powers[1]], powers[2:]))
        tap_delays = np.concatenate(([delays[0]], delays[2:]))
        k_factors = np.zeros(tap_powers.size)
        k_factors[0] = first_k
    else:
        tap_powers = powers
        tap_delays = delays
        k_factors = np.zeros(tap_powers.size)
    if renormalize:
        mean = float(np.dot(tap_powers, tap_delays) / tap_powers.sum())
        rms = math.sqrt(float(np.dot(tap_powers, tap_delays**2) / tap_powers.sum()) - mean**2)
        tap_delays = tap_delays / rms
    if normalize_power:
        tap_powers = tap_powers / tap_powers.sum()
    return TdlPowerDelayProfile(
        profile=profile,
        delay_spread_s=ds,
        delays_s=tuple(float(t) for t in tap_delays * ds),
        mean_powers=tuple(float(p) for p in tap_powers),
        k_factors=tuple(float(k) for k in k_factors),
        model_k_factor_db=float(k_model),
    )


@dataclass(frozen=True, eq=False)
class TdlChannelRealization:
    """One drawn TDL channel: per tap, per realization, the sinusoid arrival angles, weights and LOS phase.

    Evaluate it at any times with ``tap_gains``; successive time windows of one realization join without a seam,
    which a long waveform split into blocks needs. The arrays are read-only. Shapes: ``arrival_angles_rad`` and
    ``weights`` (n_taps, n_realizations, n_sinusoids); ``los_phases_rad`` (n_taps, n_realizations), used only for
    taps with K > 0.
    """

    pdp: TdlPowerDelayProfile
    max_doppler_hz: float
    arrival_angles_rad: np.ndarray
    weights: np.ndarray
    los_phases_rad: np.ndarray

    def __post_init__(self) -> None:
        # Checked for hand-built realizations too, and every array is rebuilt on an immutable bytes buffer, so
        # its writeable flag cannot be switched back on.
        _require(isinstance(self.pdp, TdlPowerDelayProfile), "pdp must be a TdlPowerDelayProfile")
        fd = _real_scalar(self.max_doppler_hz, "max_doppler_hz", non_negative=True)
        angles = np.asarray(self.arrival_angles_rad)
        weights = np.asarray(self.weights)
        los = np.asarray(self.los_phases_rad)
        _require(angles.ndim == 3 and angles.shape[0] == self.pdp.n_taps, "arrival_angles_rad must be (taps, R, n)")
        taps, r, n = angles.shape
        _require(r >= 1 and MIN_SINUSOIDS <= n <= MAX_SINUSOIDS, "need R >= 1 and an allowed n_sinusoids")
        _require(weights.shape == angles.shape, "weights must have the shape of arrival_angles_rad")
        _require(los.shape == (taps, r), "los_phases_rad must be (taps, R)")
        _require(angles.dtype.kind in "iuf" and los.dtype.kind in "iuf", "angles and LOS phases must be real")
        _require(weights.dtype.kind in "iufc", "weights must be numbers")
        for name, arr in (("arrival_angles_rad", angles), ("weights", weights), ("los_phases_rad", los)):
            _require(bool(np.all(np.isfinite(arr))), f"{name} must be finite")
        object.__setattr__(self, "max_doppler_hz", fd)
        object.__setattr__(self, "arrival_angles_rad", _frozen_array(angles, float))
        object.__setattr__(self, "weights", _frozen_array(weights, complex))
        object.__setattr__(self, "los_phases_rad", _frozen_array(los, float))

    @property
    def n_realizations(self) -> int:
        return int(self.weights.shape[1])

    @property
    def n_sinusoids(self) -> int:
        return int(self.weights.shape[2])

    def tap_gains(self, times_s) -> np.ndarray:
        """Complex tap gains at ``times_s`` (absolute seconds), shape (n_realizations, n_taps, n_times).

        A Rayleigh tap is sqrt(P_n) times the unit-power diffuse process. A Ricean tap with K-factor K is
        sqrt(P K/(K+1)) exp(j(2 pi f_S t + phi_0)) plus sqrt(P/(K+1)) times the diffuse process, with
        f_S = 0.7 f_D. The sinusoid phasor block held at once never exceeds ``_GAIN_CHUNK_ELEMENTS`` values.
        """
        t = _finite_array("times_s", times_s)
        r, n, taps = self.n_realizations, self.n_sinusoids, self.pdp.n_taps
        _require(r * taps * t.size <= MAX_GAIN_ELEMENTS, f"gains would exceed {MAX_GAIN_ELEMENTS:,} values")
        fd = self.max_doppler_hz
        fs = LOS_DOPPLER_FRACTION * fd
        gains = np.empty((r, taps, t.size), dtype=complex)
        for tap, (power, k) in enumerate(zip(self.pdp.mean_powers, self.pdp.k_factors)):
            omega = 2.0 * np.pi * fd * np.cos(self.arrival_angles_rad[tap])  # (R, n)
            weights = self.weights[tap]
            diffuse = np.empty((r, t.size), dtype=complex)
            for r0, r1, t0, t1 in _evaluation_blocks(r, n, t.size):
                phasors = np.exp(1j * omega[r0:r1, :, None] * t[None, None, t0:t1])
                diffuse[r0:r1, t0:t1] = np.einsum("rn,rnt->rt", weights[r0:r1], phasors)
            if k > 0.0:
                los = np.exp(1j * (2.0 * np.pi * fs * t[None, :] + self.los_phases_rad[tap][:, None]))
                gains[:, tap, :] = math.sqrt(power * k / (k + 1.0)) * los + math.sqrt(power / (k + 1.0)) * diffuse
            else:
                gains[:, tap, :] = math.sqrt(power) * diffuse
        return gains


def _frozen_array(arr: np.ndarray, dtype) -> np.ndarray:
    """A copy backed by an immutable bytes object: writes, and re-enabling writes, raise ValueError."""
    data = np.ascontiguousarray(arr, dtype=dtype)
    return np.frombuffer(data.tobytes(), dtype=dtype).reshape(data.shape)


def _evaluation_blocks(n_realizations: int, n_sinusoids: int, n_times: int):
    """(r0, r1, t0, t1) blocks with (r1 - r0) * n_sinusoids * (t1 - t0) <= _GAIN_CHUNK_ELEMENTS.

    Times are cut first, so even one realization with a long time vector stays under the bound; the bound holds
    whenever n_sinusoids <= _GAIN_CHUNK_ELEMENTS (``MAX_SINUSOIDS`` keeps it so at the default bound).
    """
    t_chunk = max(1, min(n_times, _GAIN_CHUNK_ELEMENTS // n_sinusoids))
    r_chunk = max(1, _GAIN_CHUNK_ELEMENTS // (n_sinusoids * t_chunk))
    for r0 in range(0, n_realizations, r_chunk):
        for t0 in range(0, n_times, t_chunk):
            yield r0, min(r0 + r_chunk, n_realizations), t0, min(t0 + t_chunk, n_times)


def _check_draw(rng, pdp, max_doppler_hz, n_realizations, n_sinusoids) -> tuple[float, int, int]:
    _require(isinstance(rng, np.random.Generator), "rng must be a numpy.random.Generator")
    _require(isinstance(pdp, TdlPowerDelayProfile), "pdp must be a TdlPowerDelayProfile")
    fd = _real_scalar(max_doppler_hz, "max_doppler_hz", non_negative=True)
    r = _positive_int(n_realizations, "n_realizations", 1)
    n = _positive_int(n_sinusoids, "n_sinusoids", MIN_SINUSOIDS)
    _require(n <= MAX_SINUSOIDS, f"n_sinusoids must be at most {MAX_SINUSOIDS}")
    _require(r * pdp.n_taps * n <= MAX_GAIN_ELEMENTS, f"the draws would exceed {MAX_GAIN_ELEMENTS:,} values")
    return fd, r, n


def draw_tdl_realization(
    rng: np.random.Generator,
    pdp: TdlPowerDelayProfile,
    max_doppler_hz: float,
    *,
    n_realizations: int = 1,
    n_sinusoids: int = 32,
) -> TdlChannelRealization:
    """Draw ``n_realizations`` independent channels of one profile; evaluate them with ``.tap_gains(times)``.

    Draws are made tap by tap in a fixed order (arrival-angle offsets, the real then imaginary parts of the
    weights, then the LOS phase of a Ricean tap), so one seed reproduces the channel for the same profile,
    ``n_realizations`` and ``n_sinusoids``. A realization depends on ``n_realizations``: seed s with R = 2 does
    not give the first two realizations of R = 3, because each tap's draws are vectorized across realizations.
    Every input is checked before the first draw, so a rejected call leaves ``rng`` untouched.
    """
    fd, r, n = _check_draw(rng, pdp, max_doppler_hz, n_realizations, n_sinusoids)
    sector = 2.0 * np.pi / n
    angles = np.empty((pdp.n_taps, r, n))
    weights = np.empty((pdp.n_taps, r, n), dtype=complex)
    los_phases = np.zeros((pdp.n_taps, r))
    for tap, k in enumerate(pdp.k_factors):
        angles[tap] = sector * (np.arange(n) + rng.random((r, n)))
        weights[tap] = (rng.standard_normal((r, n)) + 1j * rng.standard_normal((r, n))) / math.sqrt(2.0 * n)
        if k > 0.0:
            los_phases[tap] = 2.0 * np.pi * rng.random(r)
    return TdlChannelRealization(
        pdp=pdp,
        max_doppler_hz=fd,
        arrival_angles_rad=angles,
        weights=weights,
        los_phases_rad=los_phases,
    )


def tdl_tap_gains(
    rng: np.random.Generator,
    pdp: TdlPowerDelayProfile,
    max_doppler_hz: float,
    times_s,
    *,
    n_realizations: int = 1,
    n_sinusoids: int = 32,
) -> np.ndarray:
    """Draw new channels and evaluate them at ``times_s``: shape (n_realizations, n_taps, n_times).

    The same as ``draw_tdl_realization(...).tap_gains(times_s)``, with every input (times included) checked
    before the first draw. E|a_n|^2 equals the tap's mean power. ``max_doppler_hz`` = 0 gives a static
    (block-fading) channel. Each call draws a new channel: to continue one channel over a later time window,
    keep the realization from ``draw_tdl_realization`` and evaluate it again.
    """
    _check_draw(rng, pdp, max_doppler_hz, n_realizations, n_sinusoids)
    t = _finite_array("times_s", times_s)
    _require(
        int(n_realizations) * pdp.n_taps * t.size <= MAX_GAIN_ELEMENTS,
        f"gains would exceed {MAX_GAIN_ELEMENTS:,} values",
    )
    realization = draw_tdl_realization(
        rng, pdp, max_doppler_hz, n_realizations=n_realizations, n_sinusoids=n_sinusoids
    )
    return realization.tap_gains(t)


def tdl_frequency_response(pdp: TdlPowerDelayProfile, tap_gains, frequencies_hz) -> np.ndarray:
    """H(f, t) = sum_n a_n(t) exp(-j 2 pi f tau_n), shape (n_realizations, n_frequencies, n_times).

    ``frequencies_hz`` are baseband offsets from the carrier; their span may not exceed the 2 GHz the TDL models
    are defined for.
    """
    _require(isinstance(pdp, TdlPowerDelayProfile), "pdp must be a TdlPowerDelayProfile")
    gains = np.asarray(tap_gains)
    _require(gains.ndim == 3 and gains.shape[1] == pdp.n_taps, "tap_gains must have shape (R, n_taps, n_times)")
    _require(gains.size > 0, "tap_gains must not be empty")
    _require(gains.dtype.kind in "fc" and bool(np.all(np.isfinite(gains))), "tap_gains must be finite numbers")
    f = _finite_array("frequencies_hz", frequencies_hz)
    _require(
        float(f.max() - f.min()) <= TDL_MAX_BANDWIDTH_HZ,
        f"frequency span exceeds the {TDL_MAX_BANDWIDTH_HZ / 1e9:g} GHz TDL bandwidth",
    )
    steering = np.exp(-2j * np.pi * np.multiply.outer(f, np.asarray(pdp.delays_s)))  # (F, n_taps)
    return np.einsum("fk,rkt->rft", steering, gains)


def rician_k_factor_moment_estimate(samples) -> float:
    """Linear K-factor from the second and fourth moments of |h| (Greenstein et al., 1999).

    With m2 = E|h|^2 and m4 = E|h|^4, K = sqrt(2 m2^2 - m4) / (m2 - sqrt(2 m2^2 - m4)); 0 when 2 m2^2 <= m4
    (Rayleigh or more variable). It uses only the samples, not the model that made them, and it is a finite-sample
    estimate: its spread near K = 0 is large (about +/-0.15 for 40,000 Rayleigh samples).
    """
    h = np.asarray(samples).ravel()
    _require(h.size >= 2, "need at least two samples")
    _require(h.dtype.kind in "fc" and bool(np.all(np.isfinite(h))), "samples must be finite numbers")
    # K is scale-invariant: divide by the largest component magnitude first, so |h|^2 and |h|^4 neither overflow
    # for huge samples nor underflow for tiny ones.
    # Scaling by an exact power of two keeps subnormal inputs (down to 1e-320) exact.
    h = h.astype(complex)
    scale = float(max(np.max(np.abs(h.real)), np.max(np.abs(h.imag))))
    _require(scale > 0.0, "samples must not all be zero")
    exponent = int(np.frexp(scale)[1])
    h = np.ldexp(h.real, -exponent) + 1j * np.ldexp(h.imag, -exponent)
    p = np.abs(h) ** 2
    m2 = float(p.mean())
    m4 = float((p**2).mean())
    _require(math.isfinite(m2) and math.isfinite(m4) and m2 > 0.0, "sample moments must be finite and non-zero")
    disc = 2.0 * m2**2 - m4
    if disc <= 0.0:
        return 0.0
    root = math.sqrt(disc)
    if root >= m2:
        return math.inf
    return root / (m2 - root)
