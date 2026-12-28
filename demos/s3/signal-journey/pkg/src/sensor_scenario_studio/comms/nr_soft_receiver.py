"""Signal Journey SJ-2 (#2326): the receiver's error repair, from received symbols to repaired bits.

- soft demapping: a log-likelihood ratio (LLR) for each bit instead of a yes or no (max-log);
- circular-buffer bit selection at the transmitter and its soft inverse (TS 38.212 section 5.4.2.1). Adding the soft
  buffers of several transmissions is HARQ combining;
- a layered normalized min-sum decoder for any lifted LDPC base graph (TS 38.212 section 5.3.2 defines the code; the
  standard leaves the decoder to the receiver).

Every LLR here is ``ln P(bit = 0) - ln P(bit = 1)``, so positive favours 0, as in ``nr_coding_chain.descramble_llrs``.

A base graph is given as an integer array of circular shifts, one row per group of checks and one column per group of
bits, already reduced modulo the lifting size, with ``NO_EDGE`` where the standard's table has no entry.
``base_graph_array`` gives the standard's own graphs in that form.

Differs from comms/nr_link_to_system: that module predicts block errors from the SINR of an ideal code; this one repairs
actual bits. Differs from comms/nr_coding_chain: that module holds the exact bit operations; this one holds soft values.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): no conformance or real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from sensor_scenario_studio.comms.nr_ldpc_tables import base_graph_dimensions, base_graph_shifts
from sensor_scenario_studio.comms.nr_link_to_system import CodeBlocks, rate_match_order
from sensor_scenario_studio.comms.nr_ofdm_phy import Modulation, _complex_array, qam_map
from sensor_scenario_studio.comms.tr38901_tdl import _frozen_array, _positive_int, _real_scalar, _require

NO_EDGE = -1
PUNCTURED_COLUMNS = 2  # the first two bit groups are never sent (TS 38.212 section 5.3.2)
KNOWN_BIT_LLR = 1.0e4  # filler bits are known zeros at the receiver: surer than anything that arrived
MAX_ITERATIONS = 200


def qam_soft_demap(symbols, modulation: Modulation | str, noise_variance) -> np.ndarray:
    """Max-log LLR of every bit of ``symbols``, in the order of ``qam_map``.

    ``noise_variance`` is the total complex noise power on each symbol: one number, or one per symbol. After one-tap
    zero forcing it is ``N0 / |H|^2``, which is how a faded element comes to be trusted less.
    """
    modulation = Modulation(modulation)
    z = _complex_array(symbols, "symbols").ravel()
    noise = np.asarray(noise_variance, dtype=float)
    _require(noise.ndim == 0 or noise.shape == z.shape, "noise_variance must be one number or one per symbol")
    _require(bool(np.all(np.isfinite(noise) & (noise > 0.0))), "noise_variance must be positive and finite")
    q = modulation.bits_per_symbol
    patterns = (np.arange(1 << q)[:, None] >> np.arange(q - 1, -1, -1)) & 1
    points = qam_map(patterns.ravel(), modulation)
    llrs = np.empty((z.size, q))
    # The I axis carries the even bits and the Q axis the odd ones, so each axis is searched alone.
    for axis, (received, ideal) in enumerate(((z.real, points.real), (z.imag, points.imag))):
        distance = (received[:, None] - ideal) ** 2
        for bit in range(axis, q, 2):
            one = patterns[:, bit] == 1
            llrs[:, bit] = distance[:, one].min(axis=1) - distance[:, ~one].min(axis=1)
    return _frozen_array((llrs / noise.reshape(-1, 1)).ravel(), float)


# ---------------------------------------------------------------------------------- bit selection (TS 38.212 5.4.2.1)


def _sendable_positions(blocks: CodeBlocks) -> np.ndarray:
    """Positions in the circular buffer that hold a real bit, not filler."""
    first_filler = blocks.info_bits - PUNCTURED_COLUMNS * blocks.lifting_size
    positions = np.arange(blocks.sendable_bits)
    return positions + blocks.filler_bits * (positions >= first_filler)


def select_bits(buffer_bits, blocks: CodeBlocks, output_bits: int, redundancy_version: int) -> np.ndarray:
    """The ``output_bits`` coded bits one transmission sends for one code block.

    ``buffer_bits`` is the encoder's output: ``blocks.buffer_bits`` values without the punctured columns. Filler
    positions are skipped, so whatever marks them there is ignored.
    """
    order = rate_match_order(blocks, output_bits, redundancy_version)
    buffer = np.asarray(buffer_bits)
    _require(buffer.shape == (blocks.buffer_bits,), f"buffer_bits must hold {blocks.buffer_bits} values")
    sendable = buffer[_sendable_positions(blocks)]
    _require(sendable.dtype.kind in "biu" and bool(np.all((sendable == 0) | (sendable == 1))),
             "the bits to send must be 0 or 1")
    return _frozen_array(sendable[order], np.uint8)


def recover_soft_bits(llrs, blocks: CodeBlocks, redundancy_version: int) -> np.ndarray:
    """Soft inverse of ``select_bits``: one LLR per sendable bit, repeats added and bits never sent left at 0.

    The results of several transmissions of one block may simply be added.
    """
    values = _llrs(llrs, "llrs")
    order = rate_match_order(blocks, values.size, redundancy_version)
    return _frozen_array(np.bincount(order, weights=values, minlength=blocks.sendable_bits), float)


def decoder_input(soft_bits, blocks: CodeBlocks) -> np.ndarray:
    """The whole codeword for ``decode_ldpc``: nothing known on the punctured bits, certainty on the filler bits."""
    _require(isinstance(blocks, CodeBlocks), "blocks must be a CodeBlocks")
    soft = _llrs(soft_bits, "soft_bits")
    _require(soft.size == blocks.sendable_bits, f"soft_bits must hold {blocks.sendable_bits} values")
    punctured = PUNCTURED_COLUMNS * blocks.lifting_size
    codeword = np.full(punctured + blocks.buffer_bits, max(KNOWN_BIT_LLR, 10.0 * float(np.abs(soft).max())))
    codeword[:punctured] = 0.0
    codeword[punctured + _sendable_positions(blocks)] = soft
    return _frozen_array(codeword, float)


def _llrs(values, name: str) -> np.ndarray:
    arr = np.asarray(values)
    _require(arr.ndim == 1 and arr.size > 0 and arr.dtype.kind in "iuf", f"{name} must be a non-empty real vector")
    arr = arr.astype(float)
    _require(bool(np.all(np.isfinite(arr))), f"{name} must be finite")
    return arr


# --------------------------------------------------------------------------------------------------- LDPC decoding


@dataclass(frozen=True, eq=False)
class LdpcDecoding:
    """What the decoder concluded. ``failed_checks[k]`` counts the broken checks after ``k`` passes."""

    bits: np.ndarray
    success: bool  # every check holds and every bit was decided; the CRC still has the last word
    failed_checks: tuple[int, ...]

    @property
    def iterations(self) -> int:
        return len(self.failed_checks) - 1


def base_graph_array(base_graph: int, lifting_size: int) -> np.ndarray:
    """The standard's base graph 1 or 2 at ``lifting_size``, as the shift array the decoder reads."""
    rows, columns, _ = base_graph_dimensions(base_graph)
    graph = np.full((rows, columns), NO_EDGE, dtype=np.int64)
    for row, column, shift in base_graph_shifts(base_graph, lifting_size):
        graph[row, column] = shift
    return _frozen_array(graph, np.int64)


def _check_graph(shifts, lifting_size: int) -> tuple[np.ndarray, int]:
    lifting = _positive_int(lifting_size, "lifting_size", 1)
    graph = np.asarray(shifts)
    _require(graph.ndim == 2 and graph.size > 0 and graph.dtype.kind in "iu", "shifts must be a 2-D integer array")
    graph = graph.astype(np.int64)
    _require(bool(np.all((graph >= NO_EDGE) & (graph < lifting))), "shifts must be -1 or below the lifting size")
    _require(bool(np.all((graph != NO_EDGE).sum(axis=1) >= 2)), "every check needs at least two bits")
    return graph, lifting


def count_failed_checks(bits, shifts, lifting_size: int) -> int:
    """How many parity checks ``bits`` breaks: 0 for a codeword.

    An entry ``P`` is the identity matrix shifted right ``P`` times, so check ``k`` of its row reads bit
    ``(k + P) mod Z`` of its column (TS 38.212 section 5.3.2).
    """
    graph, lifting = _check_graph(shifts, lifting_size)
    word = np.asarray(bits)
    _require(word.shape == (graph.shape[1] * lifting,), f"bits must hold {graph.shape[1] * lifting} values")
    _require(word.dtype.kind in "biu" and bool(np.all((word == 0) | (word == 1))), "bits must be 0 or 1")
    return _failed(word.astype(np.uint8).reshape(-1, lifting), graph)


def _failed(word: np.ndarray, graph: np.ndarray) -> int:
    failed = 0
    for row in graph:
        parity = np.zeros(word.shape[1], dtype=np.uint8)
        for column in np.flatnonzero(row != NO_EDGE):
            parity ^= np.roll(word[column], -row[column])
        failed += int(parity.sum())
    return failed


def decode_ldpc(llrs, shifts, lifting_size: int, *, max_iterations: int = 25, scale: float = 0.75) -> LdpcDecoding:
    """Repair one codeword by layered normalized min-sum, stopping as soon as every check holds.

    Each check tells each of its bits what the others imply, only as firmly as its least certain other bit, times
    ``scale``. A bit nobody knows anything about stays undecided and the decoding is reported as failed: without that,
    a message lost entirely would pass as the all-zero codeword.
    """
    graph, lifting = _check_graph(shifts, lifting_size)
    limit = _positive_int(max_iterations, "max_iterations", 1)
    _require(limit <= MAX_ITERATIONS, f"max_iterations must be at most {MAX_ITERATIONS}")
    factor = _real_scalar(scale, "scale", positive=True)
    _require(factor <= 1.0, "scale must be at most 1")
    belief = _llrs(llrs, "llrs")
    _require(belief.size == graph.shape[1] * lifting, f"llrs must hold {graph.shape[1] * lifting} values")
    belief = belief.reshape(-1, lifting)

    layers = []
    for row in graph:
        columns = np.flatnonzero(row != NO_EDGE)
        index = (np.arange(lifting) + row[columns][:, None]) % lifting
        layers.append((columns[:, None], index, np.zeros((columns.size, lifting))))

    def outcome() -> tuple[np.ndarray, int]:
        word = (belief < 0.0).astype(np.uint8)
        return word, _failed(word, graph)

    word, failed = outcome()
    history = [failed]
    while (failed or not belief.all()) and len(history) <= limit:
        for columns, index, told in layers:
            others = belief[columns, index] - told
            size, negative = np.abs(others), others < 0.0
            order = np.argsort(size, axis=0)
            least, second = np.take_along_axis(size, order[:2], axis=0)
            weakest = np.arange(columns.size)[:, None] == order[0]
            flip = negative ^ np.logical_xor.reduce(negative, axis=0)
            told[:] = factor * np.where(weakest, second, least) * np.where(flip, -1.0, 1.0)
            belief[columns, index] = others + told
        word, failed = outcome()
        history.append(failed)
    return LdpcDecoding(
        bits=_frozen_array(word.ravel(), np.uint8),
        success=failed == 0 and bool(belief.all()),
        failed_checks=tuple(history),
    )
