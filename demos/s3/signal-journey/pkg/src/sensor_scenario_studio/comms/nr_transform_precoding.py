"""Signal Journey SJ-4 (#2326, COM-LRN-08): 3GPP TS 38.211 uplink transform precoding (DFT-s-OFDM) and PAPR.

Implements single-layer uplink transform precoding and its inverse directly from the published
3GPP specification:

- **3GPP TS 38.211 V20.0.0 (2026-12)**, Clause 6.3.1.4 (*Transform precoding*):
  - Single layer (``upsilon = 1``, ``lambda = 0``), without PT-RS or muting resources;
  - Resource-block bandwidth restriction ``M_RB^PUSCH = 2^a * 3^b * 5^c`` with non-negative
    integers ``a, b, c`` and ``1 <= M_RB^PUSCH <= MAX_RB`` (275, so the largest valid count is 270);
  - Per-OFDM-symbol unitary DFT of length ``M_sc^PUSCH = 12 * M_RB^PUSCH``:
    ``y_l(k) = (1 / sqrt(M_sc)) * sum_{i=0}^{M_sc - 1} x_l(i) * exp(-j 2 pi i k / M_sc)``,
    and its exact unitary IDFT inverse ``inverse_transform_precode``.
- **Oversampled peak-to-average power ratio (PAPR)** measurement reusing ``nr_ofdm_phy.OfdmConfig``
  and ``nr_ofdm_phy.ofdm_modulate`` directly (by enlarging ``n_fft`` by a power-of-two oversampling
  factor within ``nr_ofdm_phy.FFT_SIZES`` rather than reimplementing OFDM modulation).

What is left out of this module:
- ``pi/2``-BPSK modulation (and spectrum shaping for ``pi/2``-BPSK);
- low-peak pilots (low-PAPR DM-RS sequences and PT-RS insertion before transform precoding);
- frequency hopping (intra-slot and inter-slot PUSCH hopping);
- real power-amplifier effects (non-linear clipping, AM/AM and AM/PM distortion, spectral regrowth,
  and adjacent-channel leakage).

Differs from ``comms/nr_ofdm_phy``: that module modulates and demodulates CP-OFDM resource grids;
this module adds TS 38.211 section 6.3.1.4 DFT spreading ahead of CP-OFDM modulation and measures
its oversampled peak-to-average power reduction using ``nr_ofdm_phy.ofdm_modulate``.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): published-standard formulas with
fictional uplink waveforms and no conformance or real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from sensor_scenario_studio.comms.nr_ofdm_phy import (
    FFT_SIZES,
    MAX_RB,
    SUBCARRIERS_PER_RB,
    OfdmConfig,
    ofdm_modulate,
)
from sensor_scenario_studio.comms.tr38901_tdl import _frozen_array, _positive_int, _require


TS_38_211_VERSION = "3GPP TS 38.211 V20.0.0 (2026-12), Clause 6.3.1.4"


# ------------------------------------------------------- 1. TS 38.211 6.3.1.4 RB size validation


def is_valid_transform_precoding_rb(n_rb: int) -> bool:
    """Return True iff ``1 <= n_rb <= MAX_RB`` and ``n_rb = 2^a * 3^b * 5^c`` (TS 38.211 6.3.1.4)."""
    if isinstance(n_rb, bool) or not isinstance(n_rb, (int, np.integer)):
        return False
    val = int(n_rb)
    if val < 1 or val > MAX_RB:
        return False
    rem = val
    for prime in (2, 3, 5):
        while rem % prime == 0:
            rem //= prime
    return rem == 1


def allowed_transform_precoding_rbs(max_rb: int = MAX_RB) -> tuple[int, ...]:
    """Return every valid TS 38.211 6.3.1.4 ``M_RB^PUSCH = 2^a * 3^b * 5^c`` in ``1..max_rb``."""
    hi = _positive_int(max_rb, "max_rb", 1)
    _require(hi <= MAX_RB, f"max_rb must be at most {MAX_RB}, got {hi}")
    return tuple(n for n in range(1, hi + 1) if is_valid_transform_precoding_rb(n))


def _check_transform_rb(n_rb: int) -> int:
    n = _positive_int(n_rb, "n_rb", 1)
    _require(n <= MAX_RB, f"n_rb must be in [1, {MAX_RB}], got {n}")
    _require(
        is_valid_transform_precoding_rb(n),
        f"n_rb={n} is not allowed by TS 38.211 section 6.3.1.4 (must factor as 2^a * 3^b * 5^c)",
    )
    return n


def _check_symbol_block(symbols, n_rb: int, name: str) -> tuple[np.ndarray, int]:
    """Validate 1-D ``(L * M_sc,)`` or 2-D ``(M_sc, L)`` complex symbol block."""
    n = _check_transform_rb(n_rb)
    m_sc = n * SUBCARRIERS_PER_RB
    arr = np.asarray(symbols)
    _require(arr.size >= 1 and arr.dtype.kind in "iufc", f"{name} must be a non-empty numeric array")
    _require(bool(np.all(np.isfinite(arr))), f"{name} must contain only finite values")
    _require(arr.ndim in (1, 2), f"{name} must be 1-D (L * {m_sc},) or 2-D ({m_sc}, L), got {arr.ndim}-D")
    if arr.ndim == 1:
        _require(
            arr.size % m_sc == 0,
            f"1-D {name} length ({arr.size}) must be a multiple of M_sc = 12 * {n} = {m_sc}",
        )
    else:
        _require(
            arr.shape[0] == m_sc and arr.shape[1] >= 1,
            f"2-D {name} must have shape ({m_sc}, n_symbols) with n_symbols >= 1, got {arr.shape}",
        )
    return arr.astype(np.complex128, copy=False), m_sc


# ------------------------------------------------------- 2. Transform precoding & inverse (6.3.1.4)


def transform_precode(symbols, n_rb: int) -> np.ndarray:
    """Apply TS 38.211 section 6.3.1.4 unitary DFT transform precoding per OFDM symbol.

    Accepts either:
    - 1-D block ``(n_symbols * 12 * n_rb,)`` (concatenated sets of ``M_sc = 12 * n_rb`` symbols), or
    - 2-D resource-grid block ``(12 * n_rb, n_symbols)`` (subcarriers x OFDM symbols).

    Returns a read-only ``complex128`` array with the same shape as ``symbols``.
    """
    arr, m_sc = _check_symbol_block(symbols, n_rb, "symbols")
    if arr.ndim == 1:
        out = np.fft.fft(arr.reshape(-1, m_sc), axis=-1, norm="ortho").reshape(-1)
    else:
        out = np.fft.fft(arr, axis=0, norm="ortho")
    return _frozen_array(out, np.complex128)


def inverse_transform_precode(symbols, n_rb: int) -> np.ndarray:
    """Exact unitary IDFT inverse of ``transform_precode`` (TS 38.211 section 6.3.1.4)."""
    arr, m_sc = _check_symbol_block(symbols, n_rb, "symbols")
    if arr.ndim == 1:
        out = np.fft.ifft(arr.reshape(-1, m_sc), axis=-1, norm="ortho").reshape(-1)
    else:
        out = np.fft.ifft(arr, axis=0, norm="ortho")
    return _frozen_array(out, np.complex128)


# ----------------------------------------- 3. Oversampled PAPR reusing nr_ofdm_phy.ofdm_modulate


@dataclass(frozen=True, eq=False)
class PaprMeasurement:
    """Oversampled peak-to-average power ratio statistics of an OFDM or DFT-s-OFDM grid."""

    overall_papr_db: float
    per_symbol_papr_db: np.ndarray  # read-only 1-D float64, one per OFDM symbol (useful window)
    median_papr_db: float
    p95_papr_db: float
    p99_papr_db: float
    max_symbol_papr_db: float
    peak_power: float
    mean_power: float
    oversampling: int
    n_fft_oversampled: int


def waveform_papr_db(samples) -> float:
    """Peak-to-average power ratio in dB of a non-zero finite waveform: ``10 * log10(max(|x|^2) / mean(|x|^2))``."""
    arr = np.asarray(samples)
    _require(arr.ndim == 1 and arr.size >= 1, "samples must be a non-empty 1-D array")
    _require(arr.dtype.kind in "iufc", "samples must have a numeric dtype")
    _require(bool(np.all(np.isfinite(arr))), "samples must contain only finite values")
    power = np.abs(arr.astype(np.complex128, copy=False)) ** 2
    mean_power = float(np.mean(power))
    _require(mean_power > 0.0, "samples must have strictly positive power to measure PAPR")
    peak_power = float(np.max(power))
    return 10.0 * math.log10(peak_power / mean_power)


def oversampled_ofdm_config(config: OfdmConfig, oversampling: int = 4) -> OfdmConfig:
    """Return an ``OfdmConfig`` with ``n_fft * oversampling`` for oversampled modulation via ``nr_ofdm_phy``."""
    _require(isinstance(config, OfdmConfig), "config must be an OfdmConfig")
    os_factor = _positive_int(oversampling, "oversampling", 1)
    _require((os_factor & (os_factor - 1)) == 0, f"oversampling must be a power of 2, got {os_factor}")
    n_fft_os = config.n_fft * os_factor
    _require(
        n_fft_os in FFT_SIZES,
        f"oversampled FFT size {config.n_fft} * {os_factor} = {n_fft_os} is not in nr_ofdm_phy.FFT_SIZES {FFT_SIZES}",
    )
    return OfdmConfig(
        mu=config.mu,
        n_rb=config.n_rb,
        n_fft=n_fft_os,
        n_symbols=config.n_symbols,
        pilot_symbols=config.pilot_symbols,
        pilot_comb=config.pilot_comb,
    )


def measure_waveform_papr(
    elements,
    config: OfdmConfig,
    *,
    oversampling: int = 4,
) -> PaprMeasurement:
    """Modulate ``elements`` with ``nr_ofdm_phy.ofdm_modulate`` at ``oversampling`` and measure PAPR.

    Oversampling zero-pads the existing ``nr_ofdm_phy.ofdm_modulate`` IFFT from ``config.n_fft``
    to ``config.n_fft * oversampling`` (preserving subcarrier spacing and bandwidth while sampling
    the continuous-time baseband waveform ``oversampling`` times faster to capture inter-sample peaks).
    """
    os_config = oversampled_ofdm_config(config, oversampling=oversampling)
    waveform = ofdm_modulate(elements, os_config)
    power = np.abs(waveform) ** 2
    mean_power = float(np.mean(power))
    _require(mean_power > 0.0, "elements produce an all-zero waveform; PAPR is undefined")
    peak_power = float(np.max(power))
    overall_db = 10.0 * math.log10(peak_power / mean_power)

    # Measure each useful OFDM symbol window (excluding cyclic prefix) using os_config's timing.
    starts = os_config.symbol_starts + os_config.cp_lengths
    n_fft_os = os_config.n_fft
    per_symbol = np.empty(os_config.n_symbols, dtype=np.float64)
    for sym_idx, start in enumerate(starts.tolist()):
        per_symbol[sym_idx] = waveform_papr_db(waveform[start : start + n_fft_os])

    return PaprMeasurement(
        overall_papr_db=overall_db,
        per_symbol_papr_db=_frozen_array(per_symbol, np.float64),
        median_papr_db=float(np.percentile(per_symbol, 50.0)),
        p95_papr_db=float(np.percentile(per_symbol, 95.0)),
        p99_papr_db=float(np.percentile(per_symbol, 99.0)),
        max_symbol_papr_db=float(np.max(per_symbol)),
        peak_power=peak_power,
        mean_power=mean_power,
        oversampling=os_config.n_fft // config.n_fft,
        n_fft_oversampled=n_fft_os,
    )
