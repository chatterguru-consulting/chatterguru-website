"""COMMS-C4 (#2461): link-to-system mapping: SINR to CQI and MCS, effective SINR, BLER, HARQ and throughput.

Turns the signal quality of each resource element into block errors and throughput without simulating a decoder:

- the CQI and MCS tables of TS 38.214 (5.2.2.1-2, 5.2.2.1-3, 5.1.3.1-1 and 5.1.3.1-2) and its transport block
  size rule (section 5.1.3.2);
- base graph choice, code-block segmentation and circular-buffer rate matching with redundancy versions, from
  TS 38.212 sections 5.2.2, 5.4.2.1 and 7.2.2;
- the mutual information of the COMMS-C3 constellations with bit-by-bit decoding, and its variance (the dispersion);
- effective SINR by mutual information (MIESM) or by the exponential rule (EESM);
- block error rate from the normal approximation of finite-blocklength coding (Polyanskiy, Poor and Verdu, 2010),
  with the BICM information density (Martinez and Guillen i Fabregas, 2011);
- HARQ with soft combining: repeated bits add their SINR, element by element; new bits add their own information.

The normal approximation describes a very good code, not the NR LDPC code with a practical decoder. Real receivers
need more SNR; ``implementation_loss_db`` moves the curves by an amount the caller chooses. It is poor for blocks
of fewer than about a hundred symbols.

Not modelled: an LDPC decoder, channel-estimation error, feedback delay and errors, scheduling, limited-buffer rate
matching, more than one layer (COMMS-C6), interference and jamming (C5).

Differs from comms/nr_ofdm_phy: that module sends uncoded bits through the channel and counts errors; this one
predicts coded block errors and throughput from the SINR that module's channel gives.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): fictional links and no conformance or
real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math

import numpy as np

from sensor_scenario_studio.comms.nr_ofdm_phy import (
    SUBCARRIERS_PER_RB,
    SYMBOLS_PER_SLOT,
    MAX_RB,
    Modulation,
    OfdmConfig,
    _axis_levels,
    _axis_scale,
    _check_config,
    _snr_db,
    doppler_ici_power,
    effective_channel,
)
from sensor_scenario_studio.comms.tr38901_tdl import (
    TdlChannelRealization,
    _frozen_array,
    _positive_int,
    _real_scalar,
    _require,
)


# Pre-flight guard on one SINR array (64 MB of doubles). Peak memory at the limit is about 0.2-1.6 GB, estimated from
# runs an eighth of that size; the highest is one element in each of many cases.
MAX_SINR_ELEMENTS = 1 << 23
MAX_TRANSMISSIONS = 16  # the most HARQ transmissions one block may have here
DEFAULT_RV_SEQUENCE = (0, 2, 3, 1)  # the order used by the TS 38.104 section 8.2.1 tests
OVERHEADS_PER_PRB = (0, 6, 12, 18)  # xOverhead, TS 38.214 section 5.1.3.2
LOSS_RANGE_DB = (0.0, 30.0)


# --------------------------------------------------------------------------------------------- CQI and MCS


@dataclass(frozen=True)
class CodingScheme:
    """One CQI or MCS row: a constellation and a target code rate (stored as rate x 1024, as the tables print it)."""

    index: int
    modulation: Modulation
    rate_x1024: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "index", _positive_int(self.index, "index", 0))
        object.__setattr__(self, "modulation", Modulation(self.modulation))
        rate = _real_scalar(self.rate_x1024, "rate_x1024", positive=True)
        _require(rate < 1024.0, "rate_x1024 must be below 1024")
        object.__setattr__(self, "rate_x1024", rate)

    @property
    def code_rate(self) -> float:
        return self.rate_x1024 / 1024.0

    @property
    def spectral_efficiency(self) -> float:
        """Information bits per resource element: the tables' efficiency column."""
        return self.modulation.bits_per_symbol * self.code_rate


def _table(first_index: int, *groups) -> tuple[CodingScheme, ...]:
    rows = [(modulation, rate) for modulation, rates in groups for rate in rates]
    return tuple(CodingScheme(i, modulation, rate) for i, (modulation, rate) in enumerate(rows, start=first_index))


# TS 38.214 Table 5.2.2.1-2 (CQI table 1) and 5.2.2.1-3 (CQI table 2). CQI 0 means "out of range" and has no row.
CQI_TABLE_64QAM = _table(
    1,
    ("QPSK", (78, 120, 193, 308, 449, 602)),
    ("16QAM", (378, 490, 616)),
    ("64QAM", (466, 567, 666, 772, 873, 948)),
)
CQI_TABLE_256QAM = _table(
    1,
    ("QPSK", (78, 193, 449)),
    ("16QAM", (378, 490, 616)),
    ("64QAM", (466, 567, 666, 772, 873)),
    ("256QAM", (711, 797, 885, 948)),
)
# TS 38.214 Table 5.1.3.1-1 (MCS table 1) and 5.1.3.1-2 (MCS table 2), without the reserved rows.
MCS_TABLE_64QAM = _table(
    0,
    ("QPSK", (120, 157, 193, 251, 308, 379, 449, 526, 602, 679)),
    ("16QAM", (340, 378, 434, 490, 553, 616, 658)),
    ("64QAM", (438, 466, 517, 567, 616, 666, 719, 772, 822, 873, 910, 948)),
)
MCS_TABLE_256QAM = _table(
    0,
    ("QPSK", (120, 193, 308, 449, 602)),
    ("16QAM", (378, 434, 490, 553, 616, 658)),
    ("64QAM", (466, 517, 567, 616, 666, 719, 772, 822, 873)),
    ("256QAM", (682.5, 711, 754, 797, 841, 885, 916.5, 948)),
)
# TS 38.214 Table 6.1.4.1-1, for an uplink with transform precoding. Rows 0 and 1 are for QPSK (q = 2, no pi/2-BPSK).
MCS_TABLE_64QAM_SPREAD = _table(
    0,
    ("QPSK", (120, 157, 193, 251, 308, 379, 449, 526, 602, 679)),
    ("16QAM", (340, 378, 434, 490, 553, 616, 658)),
    ("64QAM", (466, 517, 567, 616, 666, 719, 772, 822, 873, 910, 948)),
)


# ------------------------------------------------------------------------- block size, segmentation, rate matching


@dataclass(frozen=True)
class Allocation:
    """Resource blocks and symbols of one slot given to one single-layer transport block.

    ``dmrs_re_per_prb`` counts every element kept free of data for the pilots. ``overhead_re_per_prb`` (xOverhead)
    shrinks the block size only; those elements still carry coded bits here.
    """

    n_prb: int
    n_symbols: int = SYMBOLS_PER_SLOT
    dmrs_re_per_prb: int = 24
    overhead_re_per_prb: int = 0

    def __post_init__(self) -> None:
        n_prb = _positive_int(self.n_prb, "n_prb", 1)
        _require(n_prb <= MAX_RB, f"n_prb must be at most {MAX_RB}")
        n_symbols = _positive_int(self.n_symbols, "n_symbols", 1)
        _require(n_symbols <= SYMBOLS_PER_SLOT, f"n_symbols must be at most {SYMBOLS_PER_SLOT} (one slot)")
        dmrs = _positive_int(self.dmrs_re_per_prb, "dmrs_re_per_prb", 0)
        overhead = _positive_int(self.overhead_re_per_prb, "overhead_re_per_prb", 0)
        _require(overhead in OVERHEADS_PER_PRB, f"overhead_re_per_prb must be one of {OVERHEADS_PER_PRB}")
        _require(SUBCARRIERS_PER_RB * n_symbols > dmrs + overhead, "pilots and overhead leave no element for data")
        for name, value in (
            ("n_prb", n_prb),
            ("n_symbols", n_symbols),
            ("dmrs_re_per_prb", dmrs),
            ("overhead_re_per_prb", overhead),
        ):
            object.__setattr__(self, name, value)

    @classmethod
    def from_ofdm(cls, config: OfdmConfig) -> "Allocation":
        """The allocation that fills a one-slot COMMS-C3 grid."""
        _check_config(config)
        _require(config.n_symbols == SYMBOLS_PER_SLOT, f"the grid must last one slot ({SYMBOLS_PER_SLOT} symbols)")
        _require(
            SUBCARRIERS_PER_RB % config.pilot_comb == 0, "pilot_comb must divide 12, so every block has the same pilots"
        )
        pilots = len(config.pilot_symbols) * (SUBCARRIERS_PER_RB // config.pilot_comb)
        return cls(n_prb=config.n_rb, dmrs_re_per_prb=pilots)

    @property
    def data_elements(self) -> int:
        """Resource elements that carry coded bits."""
        return self.n_prb * (SUBCARRIERS_PER_RB * self.n_symbols - self.dmrs_re_per_prb)

    @property
    def sizing_elements(self) -> int:
        """N_RE of section 5.1.3.2 step 1: at most 156 elements per block count towards the block size."""
        per_prb = SUBCARRIERS_PER_RB * self.n_symbols - self.dmrs_re_per_prb - self.overhead_re_per_prb
        return self.n_prb * min(156, per_prb)


# TS 38.214 Table 5.1.3.2-1: the 93 block sizes up to 3824 bits.
# fmt: off
_SMALL_TBS = (
    24, 32, 40, 48, 56, 64, 72, 80, 88, 96, 104, 112, 120, 128, 136, 144, 152, 160, 168, 176, 184, 192, 208,
    224, 240, 256, 272, 288, 304, 320, 336, 352, 368, 384, 408, 432, 456, 480, 504, 528, 552, 576, 608, 640,
    672, 704, 736, 768, 808, 848, 888, 928, 984, 1032, 1064, 1128, 1160, 1192, 1224, 1256, 1288, 1320, 1352,
    1416, 1480, 1544, 1608, 1672, 1736, 1800, 1864, 1928, 2024, 2088, 2152, 2216, 2280, 2408, 2472, 2536, 2600,
    2664, 2728, 2792, 2856, 2976, 3104, 3240, 3368, 3496, 3624, 3752, 3824,
)
# fmt: on


def _check_scheme(scheme) -> None:
    _require(isinstance(scheme, CodingScheme), "scheme must be a CodingScheme (a CQI or MCS row)")


def _check_allocation(allocation) -> None:
    _require(isinstance(allocation, Allocation), "allocation must be an Allocation")


def transport_block_size(allocation: Allocation, scheme: CodingScheme) -> int:
    """Information bits of one transport block on one layer (TS 38.214 section 5.1.3.2, steps 1 to 4)."""
    _check_allocation(allocation)
    _check_scheme(scheme)
    rate = scheme.code_rate
    n_info = allocation.sizing_elements * rate * scheme.modulation.bits_per_symbol  # exact: the rate is k/2048
    if n_info <= 3824:
        step = 1 << max(3, math.floor(math.log2(n_info)) - 6)
        quantized = max(24, step * math.floor(n_info / step))
        return next(size for size in _SMALL_TBS if size >= quantized)
    step = 1 << (math.floor(math.log2(n_info - 24)) - 5)
    quantized = max(3840, step * math.floor((n_info - 24) / step + 0.5))  # ties go up
    if rate <= 0.25:
        blocks = math.ceil((quantized + 24) / 3816)
    elif quantized > 8424:
        blocks = math.ceil((quantized + 24) / 8424)
    else:
        blocks = 1
    return 8 * blocks * math.ceil((quantized + 24) / (8 * blocks)) - 24


_LIFTING_SIZES = tuple(sorted(a << j for a in (2, 3, 5, 7, 9, 11, 13, 15) for j in range(8) if a << j <= 384))
_RV_START = {1: (0, 17, 33, 56), 2: (0, 13, 25, 43)}  # in units of the lifting size, full buffer (Table 5.4.2.1-2)


@dataclass(frozen=True)
class CodeBlocks:
    """How a transport block is cut into LDPC code blocks (TS 38.212 sections 7.2.1, 7.2.2 and 5.2.2)."""

    base_graph: int
    n_blocks: int
    info_bits: int  # K': bits per code block, CRCs included
    lifting_size: int  # Z_c

    def __post_init__(self) -> None:
        for name in ("base_graph", "n_blocks", "info_bits", "lifting_size"):
            object.__setattr__(self, name, _positive_int(getattr(self, name), name, 1))
        _require(self.base_graph in (1, 2), "base_graph must be 1 or 2")
        _require(self.lifting_size in _LIFTING_SIZES, "lifting_size is not in TS 38.212 Table 5.3.2-1")
        _require(2 * self.lifting_size < self.info_bits, "info_bits must exceed the 2 Z_c bits that are never sent")
        _require(self.filler_bits >= 0, "info_bits do not fit the base graph at this lifting size")

    @property
    def buffer_bits(self) -> int:
        """N: the circular buffer's length, filler bits included (the first 2 Z_c information bits are never sent)."""
        return (66 if self.base_graph == 1 else 50) * self.lifting_size

    @property
    def filler_bits(self) -> int:
        return (22 if self.base_graph == 1 else 10) * self.lifting_size - self.info_bits

    @property
    def sendable_bits(self) -> int:
        return self.buffer_bits - self.filler_bits


def segment_transport_block(tbs: int, code_rate: float) -> CodeBlocks:
    """Code blocks of a ``tbs``-bit transport block first sent at ``code_rate``."""
    size = _positive_int(tbs, "tbs", 1)
    rate = _real_scalar(code_rate, "code_rate", positive=True)
    _require(rate < 1.0, "code_rate must be below 1")
    graph = 2 if size <= 292 or (size <= 3824 and rate <= 0.67) or rate <= 0.25 else 1
    with_crc = size + (24 if size > 3824 else 16)
    largest = 8448 if graph == 1 else 3840
    blocks = 1 if with_crc <= largest else math.ceil(with_crc / (largest - 24))
    total = with_crc if blocks == 1 else with_crc + 24 * blocks
    _require(total % blocks == 0, "tbs does not split into equal code blocks; use transport_block_size")
    info = total // blocks
    if graph == 1:
        columns = 22
    else:
        columns = 10 if with_crc > 640 else 9 if with_crc > 560 else 8 if with_crc > 192 else 6
    lifting = next(z for z in _LIFTING_SIZES if columns * z >= info)
    return CodeBlocks(base_graph=graph, n_blocks=blocks, info_bits=info, lifting_size=lifting)


def block_output_bits(allocation: Allocation, scheme: CodingScheme, n_blocks: int) -> tuple[tuple[int, int], ...]:
    """((coded bits sent, how many code blocks get that many), ...) in one transmission (TS 38.212 section 5.4.2.1)."""
    _check_allocation(allocation)
    _check_scheme(scheme)
    blocks = _positive_int(n_blocks, "n_blocks", 1)
    elements, extra = divmod(allocation.data_elements, blocks)
    _require(elements >= 1, "more code blocks than data elements")
    q = scheme.modulation.bits_per_symbol
    sizes = ((elements * q, blocks - extra), ((elements + 1) * q, extra))
    return tuple((bits, count) for bits, count in sizes if count)


def _first_sent_bit(blocks: CodeBlocks, redundancy_version: int) -> int:
    """Where a redundancy version starts, counted in sendable bits of the circular buffer (filler bits skipped)."""
    _require(isinstance(blocks, CodeBlocks), "blocks must be a CodeBlocks")
    rv = _positive_int(redundancy_version, "redundancy_version", 0)
    _require(rv <= 3, "redundancy_version must be 0 to 3")
    start = _RV_START[blocks.base_graph][rv] * blocks.lifting_size
    # Filler occupies information bits K' to K - 1; the buffer drops the first 2 Z_c information bits.
    first_filler = blocks.info_bits - 2 * blocks.lifting_size
    return start - min(max(start - first_filler, 0), blocks.filler_bits)


def rate_match_order(blocks: CodeBlocks, output_bits: int, redundancy_version: int) -> np.ndarray:
    """Which sendable bit of the circular buffer each of ``output_bits`` transmitted bits is, in sending order.

    Bit selection of TS 38.212 section 5.4.2.1: read from the redundancy version's start, skip filler bits, wrap
    around. The whole buffer is used (no limited-buffer rate matching).
    """
    start = _first_sent_bit(blocks, redundancy_version)
    sent = _positive_int(output_bits, "output_bits", 1)
    return (start + np.arange(sent)) % blocks.sendable_bits


def rate_match_counts(blocks: CodeBlocks, output_bits: int, redundancy_version: int) -> np.ndarray:
    """How often one transmission of ``output_bits`` bits sends each sendable bit (see ``rate_match_order``)."""
    start = _first_sent_bit(blocks, redundancy_version)
    sent = _positive_int(output_bits, "output_bits", 1)
    total = blocks.sendable_bits
    counts = np.full(total, sent // total, dtype=np.int64)
    counts[(start + np.arange(sent % total)) % total] += 1
    return counts


# ------------------------------------------------------------------------------------ mutual information per symbol

_GRID_MIN_DB = -40.0
_GRID_STEP_DB = 0.2
_SATURATED_LOSS_BITS = 1e-12  # beyond this the constellation carries all its bits


def _log_sum_exp(metric: np.ndarray) -> np.ndarray:
    """log(sum(exp(metric))) over the first axis, without underflow."""
    largest = metric.max(axis=0)
    return largest + np.log(np.sum(np.exp(metric - largest), axis=0))


class _InformationCurve:
    """Mean and variance of the BICM information density of one constellation against SNR.

    For Gray-mapped square QAM the two axes are independent, so one axis is integrated numerically and doubled. With
    bit log-likelihood ratios L (positive when they favour the bit sent), the density is sum(1 - log2(1 + e^-L)).
    The mean ``loss`` q - I is stored, on a log scale, so the curve stays accurate where I approaches q.
    """

    def __init__(self, modulation: Modulation) -> None:
        self.bits = modulation.bits_per_symbol
        half = self.bits // 2
        levels = _axis_levels(half) / _axis_scale(modulation)
        patterns = np.arange(levels.size)
        ones = np.array([(patterns >> j) & 1 for j in range(half)], dtype=bool)  # (bit, level)
        noise = np.arange(-10.0, 10.0 + 1e-9, 0.05)
        weight = np.exp(-0.5 * noise**2)
        sent = np.flatnonzero(levels > 0.0)  # the axis is symmetric, so its positive half is enough
        weight /= weight.sum() * sent.size
        grid, loss, variance = [], [], []
        snr_db = _GRID_MIN_DB
        while True:
            points = math.sqrt(2.0 * 10.0 ** (snr_db / 10.0)) * levels  # in units of the per-axis noise deviation
            metric = -0.5 * (points[sent][:, None] + noise - points[:, None, None]) ** 2  # (candidate, sent, noise)
            missing = np.zeros((sent.size, noise.size))
            for bit in ones:
                llr = _log_sum_exp(metric[~bit]) - _log_sum_exp(metric[bit])
                missing += np.logaddexp(0.0, np.where(bit[sent][:, None], llr, -llr)) / math.log(2.0)
            mean = float(np.sum(weight * missing))
            grid.append(snr_db)
            loss.append(2.0 * mean)
            variance.append(2.0 * float(np.sum(weight * (missing - mean) ** 2)))
            if loss[-1] < _SATURATED_LOSS_BITS:
                break
            snr_db = round(snr_db + _GRID_STEP_DB, 6)
        self.min_snr, self.max_snr = 10.0 ** (grid[0] / 10.0), 10.0 ** (grid[-1] / 10.0)
        self._min_db, self._max_db = grid[0], grid[-1]
        from scipy.interpolate import CubicSpline  # here, so a browser lesson that never calls this needs no SciPy

        self._log_loss = CubicSpline(grid, np.log(loss))
        self._log_variance = CubicSpline(grid, np.log(variance))
        self._fine_db = np.linspace(grid[0], grid[-1], 40 * (len(grid) - 1) + 1)
        self._fine_log_loss = self._log_loss(self._fine_db)

    def _evaluate(self, snr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(loss in bits, variance in bits^2). Both I and the variance are proportional to SNR below the grid."""
        inside = np.clip(snr, self.min_snr, self.max_snr)
        db = np.clip(10.0 * np.log10(inside), self._min_db, self._max_db)
        loss, variance = np.exp(self._log_loss(db)), np.exp(self._log_variance(db))
        low = np.minimum(snr / self.min_snr, 1.0)
        saturated = snr > self.max_snr
        loss = np.where(saturated, 0.0, self.bits - (self.bits - loss) * low)
        return loss, np.where(saturated, 0.0, variance * low)

    def loss(self, snr: np.ndarray) -> np.ndarray:
        return self._evaluate(snr)[0]

    def variance(self, snr: np.ndarray) -> np.ndarray:
        return self._evaluate(snr)[1]

    def inverse(self, loss: np.ndarray) -> np.ndarray:
        """SNR whose loss is ``loss``; the top of the grid where the constellation is saturated."""
        target = np.log(np.maximum(loss, _SATURATED_LOSS_BITS))
        db = np.interp(-target, -self._fine_log_loss, self._fine_db)
        for _ in range(2):
            db = np.clip(db - (self._log_loss(db) - target) / self._log_loss(db, 1), self._min_db, self._max_db)
        low = (self.bits - loss) / (self.bits - math.exp(self._fine_log_loss[0]))
        return np.where(low < 1.0, self.min_snr * np.maximum(low, 0.0), 10.0 ** (db / 10.0))


@lru_cache(maxsize=None)
def _curve(modulation: Modulation) -> _InformationCurve:
    return _InformationCurve(modulation)


def _sinr_array(values, name: str = "sinr") -> np.ndarray:
    arr = np.asarray(values)
    _require(arr.size >= 1 and arr.dtype.kind in "iuf", f"{name} must be a non-empty array of real numbers")
    _require(arr.size <= MAX_SINR_ELEMENTS, f"{name} would exceed {MAX_SINR_ELEMENTS:,} values")
    arr = arr.astype(float)
    _require(bool(np.all(np.isfinite(arr)) and np.all(arr >= 0.0)), f"{name} must be finite, linear and non-negative")
    return arr


def bicm_information(modulation: Modulation | str, sinr) -> np.ndarray:
    """Mutual information in bits per symbol at linear SINR, for Gray QAM whose bits are decoded separately."""
    curve = _curve(Modulation(modulation))
    return curve.bits - curve.loss(_sinr_array(sinr))


def bicm_dispersion(modulation: Modulation | str, sinr) -> np.ndarray:
    """Variance of the information density, in bits^2 per symbol: how much short blocks fluctuate."""
    return _curve(Modulation(modulation)).variance(_sinr_array(sinr))


# ------------------------------------------------------------------------------------------------ effective SINR


def miesm_effective_sinr(modulation: Modulation | str, sinr, axis: int = -1) -> np.ndarray:
    """The flat SINR with the same mean mutual information as the elements along ``axis``.

    Where the mean loss is under 1e-12 bit the constellation is saturated, and the lowest such SINR is returned.
    """
    curve = _curve(Modulation(modulation))
    arr = _sinr_array(sinr)
    return curve.inverse(np.mean(curve.loss(arr), axis=_axis(arr, axis)))


def eesm_effective_sinr(sinr, beta: float, axis: int = -1) -> np.ndarray:
    """Exponential effective SINR, -beta ln(mean(exp(-sinr/beta))).

    ``beta`` must be calibrated for each modulation and code rate; the module gives no values. Bounds on the error of
    BPSK and QPSK give beta = 1 and 2; denser constellations need larger values.
    """
    b = _real_scalar(beta, "beta", positive=True)
    arr = _sinr_array(sinr)
    axis = _axis(arr, axis)
    worst = np.min(arr, axis=axis, keepdims=True)  # factored out, so strong elements cannot underflow to log(0)
    # exp and log near 1 lose the answer once beta dwarfs the spread; expm1 and log1p keep it, down to the plain mean.
    drop = np.mean(np.expm1(-(arr - worst) / b), axis=axis, keepdims=True)
    return np.squeeze(worst - b * np.log1p(drop), axis=axis)


def _axis(arr: np.ndarray, axis) -> int:
    _require(arr.ndim >= 1, "sinr needs at least one axis to average over")
    _require(isinstance(axis, (int, np.integer)) and not isinstance(axis, bool), "axis must be an int")
    _require(-arr.ndim <= axis < arr.ndim, "axis is out of range")
    return int(axis)


# -------------------------------------------------------------------------------------------------- BLER and HARQ


def normal_approximation_bler(information_bits, dispersion_bits2, info_bits: int, n_symbols: float) -> np.ndarray:
    """Error probability of the best code carrying ``info_bits`` bits: Q((I - k + 0.5 log2 n) / sqrt(V)).

    I and V are the block's total mutual information and dispersion over its ``n_symbols`` symbols.
    """
    from scipy.special import ndtr  # see the spline import above

    total = _sinr_array(information_bits, "information_bits")
    spread = np.sqrt(_sinr_array(dispersion_bits2, "dispersion_bits2"))
    k = _positive_int(info_bits, "info_bits", 1)
    _require(k <= 1 << 53, "info_bits is too large")
    n = _real_scalar(n_symbols, "n_symbols", positive=True)
    margin = total - k + 0.5 * math.log2(n)
    with np.errstate(divide="ignore", invalid="ignore"):
        score = np.where(spread > 0.0, margin / spread, np.where(margin > 0.0, np.inf, -np.inf))
    return ndtr(-score)


@dataclass(frozen=True, eq=False)
class HarqPerformance:
    """Block errors of one transport block after each HARQ transmission.

    ``residual_bler[..., t]`` is the probability that the block is still wrong after t + 1 transmissions. Leading
    axes are channel realizations (or any other cases).
    """

    transport_block_bits: int
    residual_bler: np.ndarray

    @property
    def mean_transmissions(self) -> np.ndarray:
        """Transmissions used per block: one, plus one more each time the block is still wrong and tries remain."""
        return 1.0 + np.sum(self.residual_bler[..., :-1], axis=-1)

    @property
    def throughput_bits_per_slot(self) -> float:
        """Delivered bits per slot used, over all leading cases: mean bits delivered / mean transmissions."""
        delivered = self.transport_block_bits * float(np.mean(1.0 - self.residual_bler[..., -1]))
        return delivered / float(np.mean(self.mean_transmissions))


def _check_rv(rv_sequence, n_transmissions: int) -> tuple[int, ...]:
    _require(isinstance(rv_sequence, (tuple, list)), "rv_sequence must be a tuple or list")
    rvs = tuple(_positive_int(rv, "rv_sequence", 0) for rv in rv_sequence)
    _require(all(rv <= 3 for rv in rvs), "redundancy versions must be 0 to 3")
    _require(len(rvs) >= n_transmissions, "rv_sequence must name a redundancy version for every transmission")
    return rvs[:n_transmissions]


def _loss_factor(implementation_loss_db) -> float:
    loss = _real_scalar(implementation_loss_db, "implementation_loss_db")
    lo, hi = LOSS_RANGE_DB
    _require(lo <= loss <= hi, f"implementation_loss_db must be within {lo:g} to {hi:g} dB")
    return 10.0 ** (-loss / 10.0)


def harq_performance(
    allocation: Allocation,
    scheme: CodingScheme,
    sinr,
    *,
    rv_sequence=DEFAULT_RV_SEQUENCE,
    implementation_loss_db: float = 0.0,
) -> HarqPerformance:
    """Residual block error rate after each transmission of one transport block.

    ``sinr`` is linear with shape (..., T, elements): what each resource element would see in each of T transmissions.
    Elements are averaged by MIESM, so any sample of the allocation will do; a flat channel needs only one. Every
    transmission uses the same allocation, with its elements in the same order.

    The receiver keeps soft bits. Transmissions with the same redundancy version put the same bits on the same
    elements, so their SINRs add element by element before averaging: exact Chase combining. A bit that two different
    redundancy versions share lands on unrelated elements, and the two averaged SINRs are added, an approximation. A
    bit sent for the first time adds its own information. The transport block fails if any code block does. A block
    that has decoded is never sent again, so the residual error rate cannot rise.
    """
    arr = _sinr_array(sinr) * _loss_factor(implementation_loss_db)
    _require(arr.ndim >= 2, "sinr needs two last axes: transmissions and resource elements")
    n_tx = arr.shape[-2]
    _require(n_tx <= MAX_TRANSMISSIONS, f"at most {MAX_TRANSMISSIONS} transmissions")
    rvs = _check_rv(rv_sequence, n_tx)
    _check_scheme(scheme)
    effective = {}
    for t, rv in enumerate(rvs):
        same = [earlier for earlier in range(t + 1) if rvs[earlier] == rv]
        effective[t] = miesm_effective_sinr(scheme.modulation, arr[..., same, :].sum(axis=-2))
    return _harq(allocation, scheme, effective, rvs)


def _harq(allocation, scheme, effective: dict[int, np.ndarray], rvs: tuple[int, ...]) -> HarqPerformance:
    """``effective[t]``: the effective SINR of every transmission up to t that used redundancy version ``rvs[t]``."""
    tbs = transport_block_size(allocation, scheme)
    blocks = segment_transport_block(tbs, scheme.code_rate)
    q = scheme.modulation.bits_per_symbol
    curve = _curve(scheme.modulation)
    versions = tuple(dict.fromkeys(rvs))
    log_good = np.zeros(effective[0].shape + (len(rvs),))  # log P[every code block is right]: tiny errors keep digits
    for output_bits, n_blocks in block_output_bits(allocation, scheme, blocks.n_blocks):
        counts = np.array([rate_match_counts(blocks, output_bits, rv) for rv in versions])
        # Bits sent by the same versions carry the same information, so only the few distinct cases are evaluated.
        cases, bits = np.unique(counts, axis=1, return_counts=True)
        latest: dict[int, np.ndarray] = {}
        for t, rv in enumerate(rvs):
            latest[rv] = effective[t]
            used = [versions.index(v) for v in latest]
            combined = sum(latest[v][..., None] * cases[k] for v, k in zip(latest, used))  # (..., cases)
            loss, variance = curve._evaluate(combined)
            information = np.sum((1.0 - loss / q) * bits, axis=-1)
            dispersion = np.sum(variance / q * bits, axis=-1)
            distinct = float(bits[cases[used].any(axis=0)].sum())
            bler = normal_approximation_bler(np.maximum(information, 0.0), dispersion, blocks.info_bits, distinct / q)
            with np.errstate(divide="ignore"):
                log_good[..., t] += n_blocks * np.log1p(-bler)
    residual = np.minimum.accumulate(-np.expm1(log_good), axis=-1) + 0.0  # + 0.0 turns -0.0 into 0.0
    return HarqPerformance(tbs, _frozen_array(residual, float))


# ------------------------------------------------------------------------------------------------ link adaptation


def _highest_index(allocation, table, sinr, target_bler, implementation_loss_db, none: int) -> np.ndarray:
    target = _real_scalar(target_bler, "target_bler", positive=True)
    _require(target < 1.0, "target_bler must be below 1")
    _require(isinstance(table, tuple) and len(table) >= 1, "table must be a non-empty tuple of CodingScheme rows")
    for scheme in table:
        _check_scheme(scheme)
    arr = _sinr_array(sinr) * _loss_factor(implementation_loss_db)
    _require(arr.ndim >= 1, "sinr needs a last axis of resource elements")
    effective = {m: miesm_effective_sinr(m, arr) for m in {scheme.modulation for scheme in table}}
    best = np.full(arr.shape[:-1], none, dtype=np.int64)
    for scheme in table:
        once = _harq(allocation, scheme, {0: effective[scheme.modulation]}, (0,))
        best = np.where(once.residual_bler[..., 0] <= target, np.maximum(best, scheme.index), best)
    return best


def select_cqi(
    allocation: Allocation,
    sinr,
    table: tuple[CodingScheme, ...] = CQI_TABLE_64QAM,
    *,
    target_bler: float = 0.1,
    implementation_loss_db: float = 0.0,
) -> np.ndarray:
    """Highest CQI whose first transmission meets ``target_bler``; 0 ("out of range") if none does.

    ``sinr`` is linear with shape (..., resource elements). The 10% default is the target TS 38.214 section 5.2.2.1
    sets for these two CQI tables. The block fills ``allocation``, which stands in for the CSI reference resource.
    """
    return _highest_index(allocation, table, sinr, target_bler, implementation_loss_db, 0)


def select_mcs(
    allocation: Allocation,
    sinr,
    table: tuple[CodingScheme, ...] = MCS_TABLE_64QAM,
    *,
    target_bler: float = 0.1,
    implementation_loss_db: float = 0.0,
) -> np.ndarray:
    """Highest MCS whose first transmission meets ``target_bler``; -1 if none does. ``sinr`` as in ``select_cqi``."""
    return _highest_index(allocation, table, sinr, target_bler, implementation_loss_db, -1)


def data_element_sinr(
    config: OfdmConfig, realization: TdlChannelRealization, es_n0_db: float, *, start_time_s: float = 0.0
) -> np.ndarray:
    """Linear SINR of every data element, shape (realizations, data elements), for a receiver that knows the channel.

    |H|^2 / (N0 + ICI): H is COMMS-C3's ``effective_channel`` and ICI its mean Doppler leakage on that subcarrier,
    treated as extra noise. Elements are in the order of ``data_elements`` (frequency first). Delays must fit in the
    cyclic prefix. For independent receive antennas, add the SINRs (maximal-ratio combining).
    """
    _check_config(config)
    n0 = 10.0 ** (-_snr_db(es_n0_db) / 10.0)
    _require(isinstance(realization, TdlChannelRealization), "realization must be a TdlChannelRealization")
    _require(max(realization.pdp.delays_s) <= config.shortest_cp_s, "a tap delay exceeds the shortest cyclic prefix")
    noise = np.full(config.n_subcarriers, n0)
    if realization.max_doppler_hz > 0.0:
        noise = noise + doppler_ici_power(config, realization.pdp, realization.max_doppler_hz)
    gain = np.abs(effective_channel(config, realization, start_time_s=start_time_s)) ** 2
    return (gain / noise[None, :, None]).transpose(0, 2, 1)[:, ~config.pilot_mask.T]
