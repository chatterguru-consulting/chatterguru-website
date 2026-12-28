"""COMMS-C3 (#2454): CP-OFDM physical-layer reference: numerology, resource grid, QAM, LS estimation and EVM.

Educational, uncoded, single-antenna link built from the published TS 38.211 definitions:

- numerology mu = 0 to 4 (Table 4.2-1) with the normal cyclic-prefix lengths of section 5.3.1;
- a resource grid of 12 n_rb subcarriers with data symbols and comb pilots (laid out like a type-1 DM-RS, but
  with random QPSK values, not the standard's sequence);
- Gray-mapped QPSK, 16QAM, 64QAM and 256QAM (sections 5.1.3 to 5.1.6) with hard decisions;
- a unitary CP-OFDM modulator and demodulator, with subcarrier k at (k - n_sc/2) times the subcarrier spacing;
- the COMMS-C2 TDL channel applied to the waveform, least-squares channel estimation on the pilots, one-tap
  zero-forcing equalization, EVM, and the closed-form references the results are checked against.

The channel acts on the continuous-time waveform s(t), sampled at the receiver:
y(n/fs) = sum_p a_p(t0 + n/fs) s(n/fs - tau_p). Inside one OFDM symbol s(t) is a finite sum of subcarriers, so a
delayed copy is evaluated exactly by rotating each subcarrier, for any fractional delay; nothing is rounded to
the sample grid. A copy that arrives more than one cyclic prefix late really does overlap the next symbol's FFT
window, and gains that change inside the window really do leak between subcarriers.

SNR convention: Es/N0 per resource element, with Es = 1 for data and pilots. The FFT is unitary, so complex noise
of variance N0 per time sample is also N0 per resource element. The cyclic prefix's energy is not counted in Es.

Not modelled: channel coding, soft decisions and block errors (COMMS-C4), jamming (C5), MIMO (C6), the extended
cyclic prefix, the standard's reference-signal sequences, synchronization, phase noise, amplifier effects and
transmit or receive filters. The receiver is given perfect timing on the zero-delay path. Table 4.2-1's mu = 4
(240 kHz) carries only synchronization signals in NR; here it is a waveform exercise.

Differs from environment/ambient_rf_interference: that module synthesizes OFDM-like interference with a wanted
power and spectrum for a radar receiver; this one sends known bits on a grid and receives them.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): fictional links and no conformance or
real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math

import numpy as np

from sensor_scenario_studio.comms.tr38901_tdl import (
    LOS_DOPPLER_FRACTION,
    MAX_GAIN_ELEMENTS,
    TdlChannelRealization,
    TdlPowerDelayProfile,
    _frozen_array,
    _positive_int,
    _real_scalar,
    _require,
    tdl_frequency_response,
)


SUBCARRIERS_PER_RB = 12
SYMBOLS_PER_SLOT = 14  # normal cyclic prefix
BASE_SUBCARRIER_SPACING_HZ = 15_000.0
MAX_MU = 4
MAX_RB = 275  # NR's largest carrier grid (maxNrofPhysicalResourceBlocks, TS 38.331)
FFT_SIZES = (128, 256, 512, 1024, 2048, 4096)  # multiples of 128 keep every cyclic prefix a whole sample count
# Pre-flight guard on one grid's time samples and, through a channel, on samples x (realizations + taps): the
# received waveforms plus one delayed copy per tap, 256 MB of complex values at the limit. The other working arrays
# bring a link's peak to 0.3-2.7 GB in the cases measured.
MAX_WAVEFORM_SAMPLES = 1 << 24
MAX_START_TIME_S = 1.0e5  # doubles still resolve a sample period more than 60 times over at this channel time
SNR_RANGE_DB = (-50.0, 100.0)


class Modulation(str, Enum):
    """Square, Gray-mapped constellations of TS 38.211 sections 5.1.3 to 5.1.6."""

    QPSK = "QPSK"
    QAM16 = "16QAM"
    QAM64 = "64QAM"
    QAM256 = "256QAM"

    @property
    def bits_per_symbol(self) -> int:
        return {"QPSK": 2, "16QAM": 4, "64QAM": 6, "256QAM": 8}[self.value]

    @property
    def order(self) -> int:
        return 1 << self.bits_per_symbol


@dataclass(frozen=True)
class OfdmConfig:
    """One carrier's numerology, FFT size, grid and pilot layout. The grid starts on a subframe boundary.

    Pilots sit on every ``pilot_comb``-th subcarrier (from subcarrier 0) of each symbol in ``pilot_symbols``; every
    other resource element carries data. The sample rate is ``n_fft`` times the subcarrier spacing.
    """

    mu: int = 1
    n_rb: int = 24
    n_fft: int = 512
    n_symbols: int = SYMBOLS_PER_SLOT
    pilot_symbols: tuple[int, ...] = (2, 11)
    pilot_comb: int = 2

    def __post_init__(self) -> None:
        mu = _positive_int(self.mu, "mu", 0)
        _require(mu <= MAX_MU, f"mu must be 0 to {MAX_MU}")
        n_rb = _positive_int(self.n_rb, "n_rb", 1)
        _require(n_rb <= MAX_RB, f"n_rb must be at most {MAX_RB}")
        n_fft = _positive_int(self.n_fft, "n_fft", 1)
        _require(n_fft in FFT_SIZES, f"n_fft must be one of {FFT_SIZES}")
        _require(n_rb * SUBCARRIERS_PER_RB < n_fft, "n_fft must exceed the number of subcarriers (12 n_rb)")
        n_symbols = _positive_int(self.n_symbols, "n_symbols", 1)
        _require(n_symbols * n_fft <= MAX_WAVEFORM_SAMPLES, "the grid is too long")
        comb = _positive_int(self.pilot_comb, "pilot_comb", 1)
        _require(comb <= SUBCARRIERS_PER_RB, f"pilot_comb must be at most {SUBCARRIERS_PER_RB}")
        _require(isinstance(self.pilot_symbols, (tuple, list)), "pilot_symbols must be a tuple or list")
        pilots = tuple(_positive_int(p, "pilot_symbols", 0) for p in self.pilot_symbols)
        _require(len(pilots) >= 1, "need at least one pilot symbol")
        _require(all(a < b for a, b in zip(pilots, pilots[1:])), "pilot_symbols must increase")
        _require(pilots[-1] < n_symbols, "pilot_symbols must lie inside the grid")
        _require(comb > 1 or len(pilots) < n_symbols, "the pilots leave no resource element for data")
        for name, value in (
            ("mu", mu),
            ("n_rb", n_rb),
            ("n_fft", n_fft),
            ("n_symbols", n_symbols),
            ("pilot_symbols", pilots),
            ("pilot_comb", comb),
        ):
            object.__setattr__(self, name, value)
        _require(self.n_samples <= MAX_WAVEFORM_SAMPLES, "the grid is too long")

    @property
    def subcarrier_spacing_hz(self) -> float:
        return BASE_SUBCARRIER_SPACING_HZ * (1 << self.mu)

    @property
    def sample_rate_hz(self) -> float:
        return self.n_fft * self.subcarrier_spacing_hz

    @property
    def n_subcarriers(self) -> int:
        return self.n_rb * SUBCARRIERS_PER_RB

    @property
    def occupied_bandwidth_hz(self) -> float:
        return self.n_subcarriers * self.subcarrier_spacing_hz

    @property
    def useful_symbol_s(self) -> float:
        return 1.0 / self.subcarrier_spacing_hz

    @property
    def subcarrier_frequencies_hz(self) -> np.ndarray:
        """Baseband offsets (k - n_sc/2) delta_f of section 5.3.1. Subcarrier n_sc/2 is the carrier itself."""
        return (np.arange(self.n_subcarriers) - self.n_subcarriers // 2) * self.subcarrier_spacing_hz

    @property
    def cp_lengths(self) -> np.ndarray:
        """Normal cyclic-prefix length of each symbol, in samples (section 5.3.1).

        144/2048 of the useful symbol, plus 16 kappa T_c (0.52 us) on symbols 0 and 7 * 2^mu of each subframe, so
        that every half-subframe lasts exactly 0.5 ms.
        """
        in_subframe = np.arange(self.n_symbols) % (SYMBOLS_PER_SLOT << self.mu)
        long_cp = (in_subframe == 0) | (in_subframe == 7 << self.mu)
        return np.where(long_cp, (9 + (1 << self.mu)) * self.n_fft // 128, 9 * self.n_fft // 128)

    @property
    def symbol_starts(self) -> np.ndarray:
        """First sample (of the cyclic prefix) of each symbol."""
        return np.concatenate(([0], np.cumsum(self.cp_lengths + self.n_fft)[:-1]))

    @property
    def n_samples(self) -> int:
        return int(np.sum(self.cp_lengths + self.n_fft))

    @property
    def shortest_cp_s(self) -> float:
        return float(self.cp_lengths.min() / self.sample_rate_hz)

    @property
    def pilot_subcarriers(self) -> np.ndarray:
        return np.arange(0, self.n_subcarriers, self.pilot_comb)

    @property
    def pilot_mask(self) -> np.ndarray:
        """Boolean (n_subcarriers, n_symbols): True on pilots."""
        mask = np.zeros((self.n_subcarriers, self.n_symbols), dtype=bool)
        mask[np.ix_(self.pilot_subcarriers, self.pilot_symbols)] = True
        return mask

    @property
    def n_data_elements(self) -> int:
        return self.n_subcarriers * self.n_symbols - self.pilot_subcarriers.size * len(self.pilot_symbols)

    @property
    def _bins(self) -> np.ndarray:
        return (np.arange(self.n_subcarriers) - self.n_subcarriers // 2) % self.n_fft


# ------------------------------------------------------------------------------------------------- QAM


def _axis_levels(bits_per_axis: int) -> np.ndarray:
    """Amplitude of one axis for each bit pattern (first bit most significant): the nested TS 38.211 formulas."""
    patterns = np.arange(1 << bits_per_axis)
    signs = [1 - 2 * ((patterns >> (bits_per_axis - 1 - i)) & 1) for i in range(bits_per_axis)]
    level = np.ones_like(patterns)
    for depth, sign in enumerate(reversed(signs[1:]), start=1):
        level = (1 << depth) - sign * level
    return signs[0] * level


def _axis_scale(modulation: Modulation) -> float:
    return math.sqrt(2.0 * (modulation.order - 1) / 3.0)  # sqrt(2), sqrt(10), sqrt(42), sqrt(170)


def _bit_array(bits) -> np.ndarray:
    arr = np.asarray(bits)
    _require(arr.ndim == 1 and arr.size >= 1, "bits must be a non-empty 1-D array")
    _require(arr.dtype.kind in "iub", "bits must be integers or booleans")
    _require(bool(np.all((arr == 0) | (arr == 1))), "bits must be 0 or 1")
    return arr.astype(np.int64)


def _complex_array(values, name: str) -> np.ndarray:
    arr = np.asarray(values)
    _require(arr.size >= 1 and arr.dtype.kind in "iufc", f"{name} must be a non-empty array of numbers")
    _require(bool(np.all(np.isfinite(arr))), f"{name} must be finite")
    return arr.astype(complex)


def qam_map(bits, modulation: Modulation | str) -> np.ndarray:
    """Unit-mean-power symbols. Even-numbered bits of each symbol set the I axis and odd-numbered bits the Q axis."""
    modulation = Modulation(modulation)
    arr = _bit_array(bits)
    q = modulation.bits_per_symbol
    _require(arr.size % q == 0, f"{modulation.value} needs a multiple of {q} bits")
    arr = arr.reshape(-1, q)
    weights = 1 << np.arange(q // 2 - 1, -1, -1)
    levels = _axis_levels(q // 2)
    return (levels[arr[:, 0::2] @ weights] + 1j * levels[arr[:, 1::2] @ weights]) / _axis_scale(modulation)


def qam_hard_demap(symbols, modulation: Modulation | str) -> np.ndarray:
    """Bits of the nearest constellation point of each symbol (per-axis decisions)."""
    modulation = Modulation(modulation)
    z = _complex_array(symbols, "symbols").ravel() * _axis_scale(modulation)
    half = modulation.bits_per_symbol // 2
    n_levels = 1 << half
    pattern_of_level = np.empty(n_levels, dtype=np.int64)
    pattern_of_level[(_axis_levels(half) + n_levels - 1) // 2] = np.arange(n_levels)
    shifts = np.arange(half - 1, -1, -1)
    bits = np.empty((z.size, 2 * half), dtype=np.int8)
    for axis, part in enumerate((z.real, z.imag)):
        nearest = np.clip(np.floor((part + n_levels) / 2.0), 0, n_levels - 1).astype(np.int64)
        bits[:, axis::2] = (pattern_of_level[nearest][:, None] >> shifts) & 1
    return bits.ravel()


def qam_awgn_ber(modulation: Modulation | str, es_n0_db: float) -> float:
    """Exact uncoded bit error rate of Gray-mapped square QAM in AWGN (Cho and Yoon, 2002), at Es/N0 in dB."""
    from scipy.special import erfc  # here, so a browser lesson that never calls this needs no SciPy

    modulation = Modulation(modulation)
    es_n0 = 10.0 ** (_snr_db(es_n0_db) / 10.0)
    half = modulation.bits_per_symbol // 2
    n_levels = 1 << half
    argument = math.sqrt(3.0 * es_n0 / (2.0 * (modulation.order - 1)))
    total = 0.0
    for k in range(1, half + 1):
        for i in range(n_levels - (n_levels >> k)):
            step = (i << (k - 1)) // n_levels
            weight = (1 << (k - 1)) - math.floor((i << (k - 1)) / n_levels + 0.5)
            total += (-1) ** step * weight * float(erfc((2 * i + 1) * argument))
    return total / (n_levels * half)


def _snr_db(value) -> float:
    snr = _real_scalar(value, "es_n0_db")
    lo, hi = SNR_RANGE_DB
    _require(lo <= snr <= hi, f"es_n0_db must be within {lo:g} to {hi:g} dB")
    return snr


# ------------------------------------------------------------------------------------------ grid and waveform


@dataclass(frozen=True, eq=False)
class ResourceGrid:
    """Transmitted resource elements (n_subcarriers, n_symbols) and the data bits, mapped frequency first.

    Both arrays are checked and stored as read-only copies. A hand-built grid may hold any finite data elements; that
    they carry ``bits`` is the caller's promise.
    """

    config: OfdmConfig
    modulation: Modulation
    elements: np.ndarray
    bits: np.ndarray

    def __post_init__(self) -> None:
        _check_config(self.config)
        modulation = Modulation(self.modulation)
        elements = _grid_array(self.elements, self.config, "elements", batched=False)
        _require(bool(np.all(elements[self.config.pilot_mask] != 0.0)), "every pilot must be non-zero")
        bits = _bit_array(self.bits)
        _require(bits.size == self.config.n_data_elements * modulation.bits_per_symbol, "wrong number of data bits")
        object.__setattr__(self, "modulation", modulation)
        object.__setattr__(self, "elements", _frozen_array(elements, complex))
        object.__setattr__(self, "bits", _frozen_array(bits, np.int8))


def _check_rng(rng) -> None:
    _require(isinstance(rng, np.random.Generator), "rng must be a numpy.random.Generator")


def _check_config(config) -> None:
    _require(isinstance(config, OfdmConfig), "config must be an OfdmConfig")


def random_resource_grid(
    rng: np.random.Generator, config: OfdmConfig, modulation: Modulation | str = Modulation.QPSK
) -> ResourceGrid:
    """Random data bits and random unit-power QPSK pilots on ``config``'s grid."""
    _check_rng(rng)
    _check_config(config)
    modulation = Modulation(modulation)
    bits = rng.integers(0, 2, config.n_data_elements * modulation.bits_per_symbol, dtype=np.int8)
    return resource_grid_from_bits(rng, config, bits, modulation)


def resource_grid_from_bits(
    rng: np.random.Generator, config: OfdmConfig, bits, modulation: Modulation | str = Modulation.QPSK
) -> ResourceGrid:
    """The given data bits, which must fill ``config``'s grid exactly, and random unit-power QPSK pilots."""
    _check_rng(rng)
    _check_config(config)
    modulation = Modulation(modulation)
    bits = _bit_array(bits)
    _require(bits.size == config.n_data_elements * modulation.bits_per_symbol, "wrong number of data bits")
    mask = config.pilot_mask
    elements = np.empty(mask.shape, dtype=complex)
    # Filling the transposed view walks subcarriers first, then symbols.
    elements.T[~mask.T] = qam_map(bits, modulation)
    elements.T[mask.T] = qam_map(rng.integers(0, 2, 2 * int(mask.sum())), Modulation.QPSK)
    return ResourceGrid(config=config, modulation=modulation, elements=elements, bits=bits)


def data_elements(grid_values, config: OfdmConfig) -> np.ndarray:
    """The data resource elements of one grid, in the order of ``ResourceGrid.bits`` (frequency first)."""
    _check_config(config)
    return _grid_array(grid_values, config, "grid_values", batched=False).T[~config.pilot_mask.T]


def _grid_array(values, config: OfdmConfig, name: str, *, batched: bool) -> np.ndarray:
    arr = _complex_array(values, name)
    shape = (config.n_subcarriers, config.n_symbols)
    ok = arr.shape == shape or (batched and arr.ndim == 3 and arr.shape[1:] == shape)
    _require(ok, f"{name} must have shape {shape}" + (" or (R, subcarriers, symbols)" if batched else ""))
    return arr


def ofdm_modulate(elements, config: OfdmConfig) -> np.ndarray:
    """Time samples of one grid, cyclic prefixes included, from a unitary IFFT per symbol."""
    _check_config(config)
    grid = _grid_array(elements, config, "elements", batched=False)
    return _delayed_waveform(grid, config, 0.0)


def _delayed_waveform(grid: np.ndarray, config: OfdmConfig, delay_samples: float) -> np.ndarray:
    """s((n - delay)/fs) for n = 0 .. n_samples - 1, exact for fractional delays; zero before s(t) starts."""
    n_fft, n_samples = config.n_fft, config.n_samples
    offsets = np.arange(config.n_subcarriers) - config.n_subcarriers // 2
    spectrum = np.zeros((n_fft, config.n_symbols), dtype=complex)
    spectrum[config._bins] = grid * np.exp(-2j * np.pi * offsets * delay_samples / n_fft)[:, None]
    symbols = np.fft.ifft(spectrum, axis=0, norm="ortho")
    first = math.ceil(delay_samples)  # the first sample that falls inside the delayed symbol
    out = np.zeros(n_samples, dtype=complex)
    for i, (start, cp) in enumerate(zip(config.symbol_starts.tolist(), config.cp_lengths.tolist())):
        n = np.arange(start + first, min(start + first + cp + n_fft, n_samples))
        out[n] = symbols[(n - start - cp) % n_fft, i]
    return out


def ofdm_demodulate(samples, config: OfdmConfig) -> np.ndarray:
    """Received grid from ``samples`` of shape (n_samples,) or (R, n_samples).

    Each FFT window starts right after its symbol's cyclic prefix on the zero-delay path, so any path later than
    the prefix breaks orthogonality.
    """
    _check_config(config)
    x = _complex_array(samples, "samples")
    _require(x.ndim in (1, 2) and x.shape[-1] == config.n_samples, f"samples must end in {config.n_samples} values")
    index = (config.symbol_starts + config.cp_lengths)[None, :] + np.arange(config.n_fft)[:, None]
    return np.fft.fft(x[..., index], axis=-2, norm="ortho")[..., config._bins, :]


def add_awgn(rng: np.random.Generator, samples, es_n0_db: float) -> np.ndarray:
    """Add complex white noise of variance N0 = 10^(-Es/N0 / 10) per sample, hence per resource element."""
    _check_rng(rng)
    x = _complex_array(samples, "samples")
    sigma = math.sqrt(0.5 * 10.0 ** (-_snr_db(es_n0_db) / 10.0))
    return x + sigma * (rng.standard_normal(x.shape) + 1j * rng.standard_normal(x.shape))


# --------------------------------------------------------------------------------------------- TDL channel


def _check_start_time(value) -> float:
    t0 = _real_scalar(value, "start_time_s")
    _require(abs(t0) <= MAX_START_TIME_S, f"start_time_s must be within +/-{MAX_START_TIME_S:g} s")
    return t0


def _check_doppler(config: OfdmConfig, value) -> float:
    fd = _real_scalar(value, "max_doppler_hz", non_negative=True)
    _require(fd <= config.sample_rate_hz / 2.0, "max_doppler_hz must be at most half the sample rate")
    return fd


def _check_channel(config, realization, start_time_s) -> float:
    _check_config(config)
    _require(isinstance(realization, TdlChannelRealization), "realization must be a TdlChannelRealization")
    _check_doppler(config, realization.max_doppler_hz)
    r, taps = realization.n_realizations, realization.pdp.n_taps
    n = (r + taps) * config.n_samples
    _require(n <= MAX_WAVEFORM_SAMPLES, f"realizations and taps would exceed {MAX_WAVEFORM_SAMPLES:,} samples")
    longest = int(config.cp_lengths.max()) + config.n_fft
    _require(r * taps * longest <= MAX_GAIN_ELEMENTS, f"one symbol's gains would exceed {MAX_GAIN_ELEMENTS:,} values")
    return _check_start_time(start_time_s)


def _gains(realization: TdlChannelRealization, times: np.ndarray) -> np.ndarray:
    if realization.max_doppler_hz == 0.0:  # static: one evaluation holds for every time
        return np.broadcast_to(
            realization.tap_gains(times[:1]), (realization.n_realizations, realization.pdp.n_taps, times.size)
        )
    return realization.tap_gains(times)


def transmit_through_tdl(
    elements, config: OfdmConfig, realization: TdlChannelRealization, *, start_time_s: float = 0.0
) -> np.ndarray:
    """Noise-free received samples, shape (R, n_samples), of one grid sent through every channel realization.

    ``start_time_s`` is the channel time of the first sample, so successive grids can see one continuous channel.
    Nothing is sent before the grid, so its first symbol receives no interference from an earlier one. Energy
    that arrives after the last sample is dropped.
    """
    t0 = _check_channel(config, realization, start_time_s)
    grid = _grid_array(elements, config, "elements", batched=False)
    return _propagate(grid, config, realization, t0)[0]


def _own_window_gain(gains: np.ndarray, config: OfdmConfig, realization: TdlChannelRealization, cp: int) -> np.ndarray:
    """Each tap's gain averaged over the FFT window, counting only the samples its own symbol has reached.

    ``gains`` is (R, taps, cp + n_fft) from the symbol's first sample. Inside the prefix this is the plain mean.
    """
    first = np.ceil(np.array(realization.pdp.delays_s) * config.sample_rate_hz)
    arrived = np.arange(cp, cp + config.n_fft)[None, :] >= first[:, None]
    return np.einsum("rpn,pn->rp", gains[..., cp:], arrived) / config.n_fft


def _propagate(
    grid: np.ndarray, config: OfdmConfig, realization: TdlChannelRealization, t0: float
) -> tuple[np.ndarray, np.ndarray]:
    """(received samples, ``effective_channel``) from one evaluation of the gains, the costly part."""
    fs = config.sample_rate_hz
    copies = np.empty((realization.pdp.n_taps, config.n_samples), dtype=complex)
    for tap, delay in enumerate(realization.pdp.delays_s):
        copies[tap] = _delayed_waveform(grid, config, delay * fs)
    out = np.empty((realization.n_realizations, config.n_samples), dtype=complex)
    mean_gains = np.empty((realization.n_realizations, realization.pdp.n_taps, config.n_symbols), dtype=complex)
    for i, (start, cp) in enumerate(zip(config.symbol_starts.tolist(), config.cp_lengths.tolist())):
        n = np.arange(start, start + cp + config.n_fft)
        gains = _gains(realization, t0 + n / fs)
        out[:, n] = np.einsum("rpn,pn->rn", gains, copies[:, n])
        mean_gains[..., i] = _own_window_gain(gains, config, realization, cp)
        del gains  # free this symbol's gains before the next symbol's are made
    return out, tdl_frequency_response(realization.pdp, mean_gains, config.subcarrier_frequencies_hz)


def effective_channel(
    config: OfdmConfig, realization: TdlChannelRealization, *, start_time_s: float = 0.0
) -> np.ndarray:
    """The gain H from each transmitted element to its own received element, (R, n_subcarriers, n_symbols).

    It is H(f, t) averaged over the FFT window; a path later than the cyclic prefix counts only from the sample where
    this symbol arrives. Y - H X is then exactly the interference from other symbols and other subcarriers, which
    vanishes for a static channel whose delays fit the prefix. It is the perfect estimate an LS estimate is compared to.
    """
    t0 = _check_channel(config, realization, start_time_s)
    fs = config.sample_rate_hz
    mean_gains = np.empty((realization.n_realizations, realization.pdp.n_taps, config.n_symbols), dtype=complex)
    for i, (start, cp) in enumerate(zip(config.symbol_starts.tolist(), config.cp_lengths.tolist())):
        gains = _gains(realization, t0 + (start + np.arange(cp + config.n_fft)) / fs)
        mean_gains[..., i] = _own_window_gain(gains, config, realization, cp)
        del gains  # free this symbol's gains before the next symbol's are made
    return tdl_frequency_response(realization.pdp, mean_gains, config.subcarrier_frequencies_hz)


def doppler_ici_power(config: OfdmConfig, pdp: TdlPowerDelayProfile, max_doppler_hz: float) -> np.ndarray:
    """Exact mean inter-carrier interference power on each subcarrier, for unit-power elements on every subcarrier.

    Uses the C2 channel's time correlation: J0(2 pi f_D tau) for the diffuse power and a line at 0.7 f_D for the
    LOS power. Subcarrier m leaks (1/N^2) sum_n,n' R(n - n') exp(j 2 pi (m - k)(n - n')/N) into subcarrier k.
    Every delay must fit in the shortest cyclic prefix; otherwise symbols also overlap and this raises.
    """
    from scipy.special import j0  # see theoretical_ber

    _check_config(config)
    _require(isinstance(pdp, TdlPowerDelayProfile), "pdp must be a TdlPowerDelayProfile")
    fd = _check_doppler(config, max_doppler_hz)
    _require(max(pdp.delays_s) <= config.shortest_cp_s, "a tap delay exceeds the shortest cyclic prefix")
    n_fft, n_sc = config.n_fft, config.n_subcarriers
    powers, ks = np.array(pdp.mean_powers), np.array(pdp.k_factors)
    los, diffuse = float(np.sum(powers * ks / (ks + 1.0))), float(np.sum(powers / (ks + 1.0)))

    def correlation(lag: np.ndarray) -> np.ndarray:
        phase = 2.0 * np.pi * fd * lag / config.sample_rate_hz
        return los * np.exp(1j * LOS_DOPPLER_FRACTION * phase) + diffuse * j0(phase)

    lag = np.arange(n_fft)
    folded = (n_fft - lag) * correlation(lag) + lag * correlation(lag - n_fft)
    leak = np.fft.ifft(folded).real / n_fft  # power from subcarrier k + d into k, at index d mod n_fft
    leak[0] = 0.0  # the element's own power, not interference
    cumulative = np.concatenate(([0.0], np.cumsum(leak[np.arange(-(n_sc - 1), n_sc) % n_fft])))
    k = np.arange(n_sc)
    return np.maximum(cumulative[2 * n_sc - 1 - k] - cumulative[n_sc - 1 - k], 0.0)


def doppler_ici_approximation(config: OfdmConfig, max_doppler_hz: float) -> float:
    """Small-Doppler ICI of a unit-power Jakes channel, (pi f_D T)^2 / 6 with T the useful symbol (Li and Cimini).

    An upper bound for an unlimited number of subcarriers, close to the mid-band value while f_D T is below about
    0.1. A subcarrier at the band edge sees about half of it, or more when the grid nearly fills the FFT: with no
    receive filter, leakage from one band edge then aliases onto the other (``doppler_ici_power`` includes this).
    """
    _check_config(config)
    fd = _check_doppler(config, max_doppler_hz)
    return (math.pi * fd * config.useful_symbol_s) ** 2 / 6.0


# ------------------------------------------------------------------------------------------------- receiver


def _linear_weights(nodes: np.ndarray, n: int, *, extrapolate: bool) -> np.ndarray:
    """(n, nodes) weights of linear interpolation from increasing integer ``nodes`` to 0 .. n - 1."""
    if nodes.size == 1:
        return np.ones((n, 1))
    x = np.arange(n, dtype=float)
    left = np.clip(np.searchsorted(nodes, x, side="right") - 1, 0, nodes.size - 2)
    frac = (x - nodes[left]) / (nodes[left + 1] - nodes[left])
    if not extrapolate:
        frac = np.clip(frac, 0.0, 1.0)
    weights = np.zeros((n, nodes.size))
    weights[np.arange(n), left] = 1.0 - frac
    weights[np.arange(n), left + 1] = frac
    return weights


def ls_interpolation_weights(config: OfdmConfig) -> tuple[np.ndarray, np.ndarray]:
    """Frequency (n_sc, pilots) and time (n_symbols, pilot symbols) weights of the LS estimate.

    Linear in frequency, extended past the last pilot along the same line. Linear in time between pilot symbols,
    held outside them. White noise N0 becomes estimation noise N0 * sum(Wf[k]^2) * sum(Wt[l]^2) on element (k, l).
    """
    _check_config(config)
    return (
        _linear_weights(config.pilot_subcarriers, config.n_subcarriers, extrapolate=True),
        _linear_weights(np.array(config.pilot_symbols), config.n_symbols, extrapolate=False),
    )


def ls_channel_estimate(received, transmitted: ResourceGrid) -> np.ndarray:
    """Least-squares estimate Y/X on the pilots, interpolated to the whole grid; only the pilots of X are used.

    The pilots sample the channel every ``pilot_comb`` subcarriers, so the paths' delays must stay well below
    1/(pilot_comb * subcarrier spacing), or the interpolation itself is wrong at any SNR.
    """
    _require(isinstance(transmitted, ResourceGrid), "transmitted must be a ResourceGrid")
    config = transmitted.config
    y = _grid_array(received, config, "received", batched=True)
    at = np.ix_(config.pilot_subcarriers, config.pilot_symbols)
    raw = y[(..., *at)] / transmitted.elements[at]
    wf, wt = ls_interpolation_weights(config)
    return wf @ raw @ wt.T


def equalize(received, channel) -> np.ndarray:
    """One-tap zero-forcing Y/H. Noise is amplified where the channel fades; a zero gain or an overflow is refused."""
    y, h = _complex_array(received, "received"), _complex_array(channel, "channel")
    _require(y.shape == h.shape, "received and channel must have the same shape")
    _require(bool(np.all(h != 0.0)), "the channel estimate has a zero gain")
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        z = y / h
    _require(bool(np.all(np.isfinite(z))), "the channel estimate is too small to divide by")
    return z


def evm_rms(symbols, reference) -> float:
    """RMS error vector magnitude as a fraction: sqrt(mean |z - x|^2 / mean |x|^2)."""
    z, x = _complex_array(symbols, "symbols"), _complex_array(reference, "reference")
    _require(z.shape == x.shape, "symbols and reference must have the same shape")
    power = float(np.mean(np.abs(x) ** 2))
    _require(power > 0.0, "the reference has no power")
    with np.errstate(over="ignore"):
        evm = math.sqrt(float(np.mean(np.abs(z - x) ** 2)) / power)
    _require(math.isfinite(evm), "the error vector is too large to measure")
    return evm


@dataclass(frozen=True)
class OfdmLinkResult:
    """Uncoded results of one grid, pooled over the channel realizations.

    ``channel_nmse`` is the estimate's mean squared error against ``effective_channel`` over the channel's mean
    power; it is 0 for perfect channel knowledge.
    """

    n_bits: int
    n_bit_errors: int
    evm: float
    channel_nmse: float

    @property
    def ber(self) -> float:
        return self.n_bit_errors / self.n_bits


def simulate_ofdm_link(
    rng: np.random.Generator,
    config: OfdmConfig,
    modulation: Modulation | str,
    es_n0_db: float,
    *,
    realization: TdlChannelRealization | None = None,
    start_time_s: float = 0.0,
    perfect_channel: bool = False,
) -> OfdmLinkResult:
    """Send one random grid through AWGN, or a TDL channel plus AWGN, and measure BER, EVM and estimation error.

    ``es_n0_db`` is the mean per resource element for a unit-power channel. ``perfect_channel`` equalizes with
    ``effective_channel`` instead of the LS estimate. Every argument, including the size of the request, is checked
    before the first random draw. A channel whose gains vanish or overflow is refused after it.
    """
    _check_rng(rng)
    _check_config(config)
    modulation = Modulation(modulation)
    _snr_db(es_n0_db)
    _require(isinstance(perfect_channel, (bool, np.bool_)), "perfect_channel must be a bool")
    if realization is None:
        _check_start_time(start_time_s)
        grid = random_resource_grid(rng, config, modulation)
        clean = ofdm_modulate(grid.elements, config)[None, :]
        true_channel = np.ones((1, config.n_subcarriers, config.n_symbols), dtype=complex)
    else:
        t0 = _check_channel(config, realization, start_time_s)
        grid = random_resource_grid(rng, config, modulation)
        clean, true_channel = _propagate(grid.elements, config, realization, t0)
    received = ofdm_demodulate(add_awgn(rng, clean, es_n0_db), config)
    with np.errstate(over="ignore"):
        channel_power = float(np.mean(np.abs(true_channel) ** 2))
    _require(0.0 < channel_power < math.inf, "the channel's power vanishes or overflows")
    estimate = true_channel if perfect_channel else ls_channel_estimate(received, grid)
    equalized = equalize(received, estimate)
    data = np.array([data_elements(one, config) for one in equalized])
    sent = np.broadcast_to(data_elements(grid.elements, config), data.shape)
    with np.errstate(over="ignore"):
        nmse = float(np.mean(np.abs(estimate - true_channel) ** 2)) / channel_power
    _require(math.isfinite(nmse), "the channel is too weak to compare an estimate with")
    decided = qam_hard_demap(data, modulation).reshape(data.shape[0], -1)
    return OfdmLinkResult(
        n_bits=int(decided.size),
        n_bit_errors=int(np.count_nonzero(decided != grid.bits)),
        evm=evm_rms(data, sent),
        channel_nmse=nmse,
    )
