"""Signal Journey SJ-2 (#2326): 3GPP NR coding-chain building blocks (without LDPC tables yet).

Implements the standard bit-level stages surrounding channel coding in 3GPP TS 38.212 and TS 38.211,
each with its exact receiver-side inverse:

- CRC calculation, attachment and checking for all six NR cyclic generator polynomials
  ``g_CRC24A``, ``g_CRC24B``, ``g_CRC24C``, ``g_CRC16``, ``g_CRC11`` and ``g_CRC6``
  (TS 38.212 section 5.1) plus transport-block CRC selection (section 7.2.1);
- code-block segmentation with per-block ``CRC24B`` attachment and ``<NULL>`` filler padding,
  and receiver-side rejoining with filler stripping and per-block CRC verification
  (TS 38.212 section 5.2.2), reusing ``segment_transport_block`` and ``CodeBlocks`` from
  ``comms/nr_link_to_system.py``;
- length-31 Gold pseudo-random sequence generation (TS 38.211 section 5.2.1), PDSCH scrambling
  seed construction (section 7.3.1.1), hard-bit scrambling/descrambling and soft-LLR descrambling;
- rate-matching bit interleaving and de-interleaving for hard bits and soft LLRs
  (TS 38.212 section 5.4.2.2), which spreads burst errors across code-block positions.

Not modelled here yet: LDPC base-graph matrices, encoding and decoding (TS 38.212 section 5.3.2),
circular-buffer bit selection on actual bit vectors (section 5.4.2.1), polar coding (section 5.3.1),
and multi-layer / multi-codeword transmission.

Differs from comms/nr_link_to_system: that module predicts coded BLER and throughput from SINR
using block sizes and bit counts without transforming bit vectors; this module transforms actual
bit and LLR vectors through the standard stages and their inverses.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): published-standard bit-processing
formulas with fictional parameters and no conformance or real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

import numpy as np

from sensor_scenario_studio.comms.nr_link_to_system import (
    CodeBlocks,
    segment_transport_block,
)
from sensor_scenario_studio.comms.nr_ofdm_phy import Modulation
from sensor_scenario_studio.comms.tr38901_tdl import (
    _frozen_array,
    _positive_int,
    _require,
)


MAX_BITS = 1 << 22  # Pre-flight memory guard on a single bit/LLR vector (~4 million bits)
FILLER_BIT = -1  # Explicit <NULL> sentinel in int8 code blocks (TS 38.212 section 5.2.2)
GOLD_SEQUENCE_OFFSET = 1600  # N_C (TS 38.211 section 5.2.1)
VALID_MODULATION_ORDERS = (1, 2, 4, 6, 8)  # pi/2-BPSK, QPSK, 16QAM, 64QAM, 256QAM (TS 38.212 section 5.4.2.2)
TB_CRC_THRESHOLD_BITS = 3824  # A > 3824 -> CRC24A, else CRC16 (TS 38.212 section 7.2.1)
MAX_RNTI = (1 << 16) - 1  # 65535 (TS 38.211 section 7.3.1.1)
MAX_SCRAMBLING_ID = 1023  # dataScramblingIdentityPDSCH in {0, ..., 1023}
MAX_C_INIT = (1 << 31) - 1  # 31-bit Gold sequence seed (TS 38.211 section 5.2.1)


class CrcType(str, Enum):
    """The six cyclic generator polynomials of 3GPP TS 38.212 section 5.1."""

    CRC24A = "CRC24A"
    CRC24B = "CRC24B"
    CRC24C = "CRC24C"
    CRC16 = "CRC16"
    CRC11 = "CRC11"
    CRC6 = "CRC6"

    @property
    def length(self) -> int:
        return _CRC_SPECS[self][0]

    @property
    def polynomial(self) -> int:
        """Generator polynomial including the leading D^L term."""
        return _CRC_SPECS[self][1]


# TS 38.212 section 5.1: (L, generator polynomial g(D) including D^L).
_CRC_SPECS: dict[CrcType, tuple[int, int]] = {
    CrcType.CRC24A: (24, 0x1864CFB),  # D^24+D^23+D^18+D^17+D^14+D^11+D^10+D^7+D^6+D^5+D^4+D^3+D+1
    CrcType.CRC24B: (24, 0x1800063),  # D^24+D^23+D^6+D^5+D+1
    CrcType.CRC24C: (24, 0x1B2B117),  # D^24+D^23+D^21+D^20+D^17+D^15+D^13+D^12+D^8+D^4+D^2+D+1
    CrcType.CRC16: (16, 0x11021),  # D^16+D^12+D^5+1
    CrcType.CRC11: (11, 0xE21),  # D^11+D^10+D^9+D^5+1
    CrcType.CRC6: (6, 0x61),  # D^6+D^5+1
}
CRC_POLYNOMIALS: dict[CrcType, int] = {kind: spec[1] for kind, spec in _CRC_SPECS.items()}


# -------------------------------------------------------------------------------------- input validation


def _as_bit_vector(bits, name: str = "bits", *, min_len: int = 1) -> np.ndarray:
    """Validate a 1-D binary {0, 1} bit array and return a contiguous uint8 copy."""
    arr = np.asarray(bits)
    _require(arr.ndim == 1, f"{name} must be a 1-D bit vector")
    _require(arr.size >= min_len, f"{name} must have at least {min_len} bit(s)")
    _require(arr.size <= MAX_BITS, f"{name} length {arr.size} exceeds MAX_BITS ({MAX_BITS})")
    if arr.dtype == np.bool_:
        return arr.astype(np.uint8, copy=True)
    _require(np.issubdtype(arr.dtype, np.integer), f"{name} must contain integer or boolean bits (0 or 1)")
    _require(bool(np.all((arr == 0) | (arr == 1))), f"{name} must contain only 0 and 1 values")
    return np.ascontiguousarray(arr, dtype=np.uint8)


def _as_llr_vector(llrs, name: str = "llrs", *, min_len: int = 1) -> np.ndarray:
    """Validate a 1-D finite real soft-LLR vector and return a contiguous float64 copy."""
    arr = np.asarray(llrs)
    _require(arr.ndim == 1, f"{name} must be a 1-D vector")
    _require(arr.size >= min_len, f"{name} must have at least {min_len} element(s)")
    _require(arr.size <= MAX_BITS, f"{name} length {arr.size} exceeds MAX_BITS ({MAX_BITS})")
    _require(
        np.issubdtype(arr.dtype, np.integer) or np.issubdtype(arr.dtype, np.floating),
        f"{name} must contain real numeric LLRs",
    )
    out = np.ascontiguousarray(arr, dtype=np.float64)
    _require(bool(np.all(np.isfinite(out))), f"{name} must contain only finite values")
    return out


def _resolve_crc_type(crc_type: CrcType | str) -> CrcType:
    if isinstance(crc_type, CrcType):
        return crc_type
    _require(isinstance(crc_type, str), "crc_type must be a CrcType or its string name")
    try:
        return CrcType(crc_type)
    except ValueError as exc:
        allowed = ", ".join(c.value for c in CrcType)
        raise ValueError(f"unsupported crc_type {crc_type!r}; expected one of {allowed}") from exc


def _resolve_modulation_order(modulation: Modulation | int) -> int:
    if isinstance(modulation, Modulation):
        return modulation.bits_per_symbol
    if isinstance(modulation, str):
        try:
            return Modulation(modulation).bits_per_symbol
        except ValueError as exc:
            raise ValueError(f"unsupported modulation {modulation!r}") from exc
    order = _positive_int(modulation, "modulation", 1)
    _require(
        order in VALID_MODULATION_ORDERS,
        f"modulation order Q_m must be one of {VALID_MODULATION_ORDERS}, got {order}",
    )
    return order


# -------------------------------------------------------------------------------------- CRC (TS 38.212 5.1)


@lru_cache(maxsize=len(_CRC_SPECS))
def _crc_byte_table(crc_type: CrcType) -> tuple[int, ...]:
    """256-entry MSB-first GF(2) remainder lookup table for ``crc_type``.

    For CRC lengths shorter than 8 bits (``CRC6``), the register is left-aligned into 8 bits
    so the same byte-wise shift loop handles every NR polynomial uniformly.
    """
    length, poly = _CRC_SPECS[crc_type]
    width = max(length, 8)
    align = width - length
    shifted_poly = poly << align
    top_bit = 1 << width
    mask = top_bit - 1
    shift_in = width - 8
    table = []
    for byte_val in range(256):
        reg = byte_val << shift_in
        for _ in range(8):
            reg <<= 1
            if reg & top_bit:
                reg ^= shifted_poly
        table.append(reg & mask)
    return tuple(table)


def _crc_remainder_int(bit_vec: np.ndarray, crc_type: CrcType) -> int:
    """Compute the L-bit MSB-first CRC remainder as a Python integer."""
    length, poly = _CRC_SPECS[crc_type]
    width = max(length, 8)
    align = width - length
    shifted_poly = poly << align
    top_bit = 1 << width
    mask = top_bit - 1
    shift_out = width - 8
    table = _crc_byte_table(crc_type)

    n_bits = int(bit_vec.size)
    n_bytes = n_bits // 8
    reg = 0
    if n_bytes:
        packed = np.packbits(bit_vec[: n_bytes * 8], bitorder="big").tobytes()
        for byte_val in packed:
            idx = ((reg >> shift_out) ^ byte_val) & 0xFF
            reg = ((reg << 8) & mask) ^ table[idx]
    for bit in bit_vec[n_bytes * 8 :]:
        feedback = ((reg >> (width - 1)) ^ int(bit)) & 1
        reg = (reg << 1) & mask
        if feedback:
            reg ^= shifted_poly & mask
    return reg >> align


def tb_crc_type(tbs: int) -> CrcType:
    """Transport-block CRC polynomial per TS 38.212 section 7.2.1 (CRC24A if A > 3824 else CRC16)."""
    size = _positive_int(tbs, "tbs", 1)
    return CrcType.CRC24A if size > TB_CRC_THRESHOLD_BITS else CrcType.CRC16


def compute_crc(bits, crc_type: CrcType | str) -> np.ndarray:
    """Return the L parity bits (p_0, ..., p_{L-1}) of ``bits`` under ``crc_type`` (TS 38.212 section 5.1)."""
    kind = _resolve_crc_type(crc_type)
    vec = _as_bit_vector(bits, "bits", min_len=1)
    rem = _crc_remainder_int(vec, kind)
    length = kind.length
    parity = np.fromiter(((rem >> (length - 1 - i)) & 1 for i in range(length)), dtype=np.uint8, count=length)
    return _frozen_array(parity, np.uint8)


def attach_crc(bits, crc_type: CrcType | str) -> np.ndarray:
    """Append the TS 38.212 section 5.1 CRC parity bits to ``bits``."""
    kind = _resolve_crc_type(crc_type)
    vec = _as_bit_vector(bits, "bits", min_len=1)
    parity = compute_crc(vec, kind)
    return _frozen_array(np.concatenate((vec, parity)), np.uint8)


@dataclass(frozen=True)
class CrcCheckResult:
    """Receiver-side CRC verification result (exact inverse of ``attach_crc``)."""

    payload: np.ndarray
    valid: bool
    computed_crc: np.ndarray
    received_crc: np.ndarray
    crc_type: CrcType


def check_crc(bits, crc_type: CrcType | str) -> CrcCheckResult:
    """Verify and strip the trailing CRC bits of ``bits`` (inverse of ``attach_crc``)."""
    kind = _resolve_crc_type(crc_type)
    length = kind.length
    vec = _as_bit_vector(bits, "bits", min_len=length + 1)
    payload = _frozen_array(vec[:-length], np.uint8)
    received = _frozen_array(vec[-length:], np.uint8)
    computed = compute_crc(payload, kind)
    valid = bool(np.array_equal(computed, received))
    return CrcCheckResult(
        payload=payload,
        valid=valid,
        computed_crc=computed,
        received_crc=received,
        crc_type=kind,
    )


def attach_tb_crc(transport_block_bits) -> tuple[np.ndarray, CrcType]:
    """Attach the transport-block CRC (CRC24A if A > 3824 else CRC16, TS 38.212 section 7.2.1)."""
    vec = _as_bit_vector(transport_block_bits, "transport_block_bits", min_len=1)
    kind = tb_crc_type(int(vec.size))
    return attach_crc(vec, kind), kind


def _infer_tb_crc_from_total_length(total_bits: int) -> CrcType:
    """Infer CRC16 vs CRC24A from B = A + L_TB, failing closed in the impossible gap 3841..3848."""
    size = _positive_int(total_bits, "bits_with_crc length", 17)
    if size <= TB_CRC_THRESHOLD_BITS + CrcType.CRC16.length:
        return CrcType.CRC16
    _require(
        size >= TB_CRC_THRESHOLD_BITS + 1 + CrcType.CRC24A.length,
        f"length {size} cannot arise from any transport block (A <= 3824 gives B <= 3840; A >= 3825 gives B >= 3849)",
    )
    return CrcType.CRC24A


def check_tb_crc(bits_with_crc) -> CrcCheckResult:
    """Verify and strip the transport-block CRC chosen by TS 38.212 section 7.2.1."""
    vec = _as_bit_vector(bits_with_crc, "bits_with_crc", min_len=CrcType.CRC16.length + 1)
    kind = _infer_tb_crc_from_total_length(int(vec.size))
    return check_crc(vec, kind)


# ------------------------------------------------------------------ code-block segmentation (TS 38.212 5.2.2)


@dataclass(frozen=True)
class SegmentedCodeBlocks:
    """Code blocks produced by TS 38.212 section 5.2.2 segmentation.

    ``blocks`` has shape ``(C, K)`` with ``dtype=int8``: columns ``0 .. K'-1`` hold data and
    (when ``C > 1``) trailing ``CRC24B`` bits in ``{0, 1}``; columns ``K' .. K-1`` hold
    ``FILLER_BIT`` (``-1``, representing ``<NULL>``).
    """

    spec: CodeBlocks
    blocks: np.ndarray
    has_cb_crc: bool

    @property
    def n_blocks(self) -> int:
        return self.spec.n_blocks

    @property
    def block_length(self) -> int:
        return self.spec.info_bits + self.spec.filler_bits

    @property
    def info_bits(self) -> int:
        return self.spec.info_bits

    @property
    def filler_bits(self) -> int:
        return self.spec.filler_bits


@dataclass(frozen=True)
class RejoinedTransportBlock:
    """Result of receiver-side code-block rejoining (inverse of ``segment_code_blocks``).

    ``bits`` is the B-bit sequence (transport block + transport-block CRC). When ``C == 1`` there
    are no per-code-block CRCs, so ``cb_crc_valid`` is empty and ``all_cb_crcs_valid`` is ``True``.
    """

    bits: np.ndarray
    spec: CodeBlocks
    cb_crc_valid: tuple[bool, ...]
    all_cb_crcs_valid: bool


def _expected_segmented_input_bits(spec: CodeBlocks) -> int:
    if spec.n_blocks == 1:
        return spec.info_bits
    payload_per_block = spec.info_bits - CrcType.CRC24B.length
    _require(payload_per_block >= 1, "spec.info_bits must exceed 24 when n_blocks > 1")
    return spec.n_blocks * payload_per_block


def segment_code_blocks(
    bits_with_tb_crc,
    code_rate: float | None = None,
    *,
    spec: CodeBlocks | None = None,
) -> SegmentedCodeBlocks:
    """Segment a B-bit block (TB + TB CRC) into C equal code blocks (TS 38.212 section 5.2.2).

    Reuses ``segment_transport_block`` and ``CodeBlocks`` from ``comms/nr_link_to_system.py``.
    Pass either ``code_rate`` (to derive ``CodeBlocks`` via ``segment_transport_block``) or an
    existing ``spec: CodeBlocks``, not both.
    """
    _require(
        (code_rate is None) != (spec is None),
        "provide exactly one of code_rate or spec",
    )
    vec = _as_bit_vector(bits_with_tb_crc, "bits_with_tb_crc", min_len=CrcType.CRC16.length + 1)
    if spec is None:
        tb_crc = _infer_tb_crc_from_total_length(int(vec.size))
        tbs = int(vec.size) - tb_crc.length
        spec = segment_transport_block(tbs, code_rate)
    else:
        _require(isinstance(spec, CodeBlocks), "spec must be a CodeBlocks instance")

    expected_b = _expected_segmented_input_bits(spec)
    _require(
        int(vec.size) == expected_b,
        f"bits_with_tb_crc length ({vec.size}) does not match CodeBlocks expectation ({expected_b})",
    )

    n_blocks = spec.n_blocks
    k_prime = spec.info_bits
    k_total = k_prime + spec.filler_bits
    has_cb_crc = n_blocks > 1
    payload_len = k_prime - (CrcType.CRC24B.length if has_cb_crc else 0)

    out = np.full((n_blocks, k_total), FILLER_BIT, dtype=np.int8)
    for r in range(n_blocks):
        chunk = vec[r * payload_len : (r + 1) * payload_len]
        if has_cb_crc:
            out[r, :k_prime] = attach_crc(chunk, CrcType.CRC24B)
        else:
            out[r, :k_prime] = chunk

    return SegmentedCodeBlocks(spec=spec, blocks=_frozen_array(out, np.int8), has_cb_crc=has_cb_crc)


def rejoin_code_blocks(
    code_blocks: SegmentedCodeBlocks | np.ndarray,
    spec: CodeBlocks | None = None,
) -> RejoinedTransportBlock:
    """Strip filler bits, verify/strip per-block CRC24B (if C > 1), and rejoin code blocks."""
    if isinstance(code_blocks, SegmentedCodeBlocks):
        if spec is not None:
            _require(spec == code_blocks.spec, "spec does not match SegmentedCodeBlocks.spec")
        resolved_spec = code_blocks.spec
        arr = code_blocks.blocks
    else:
        _require(isinstance(spec, CodeBlocks), "spec (CodeBlocks) is required when passing a raw array")
        resolved_spec = spec
        arr = np.asarray(code_blocks)

    n_blocks = resolved_spec.n_blocks
    k_prime = resolved_spec.info_bits
    k_total = k_prime + resolved_spec.filler_bits
    _require(arr.ndim == 2 and arr.shape == (n_blocks, k_total), f"code_blocks must have shape ({n_blocks}, {k_total})")
    _require(np.issubdtype(arr.dtype, np.integer) or arr.dtype == np.bool_, "code_blocks must contain integer bits")

    info_part = arr[:, :k_prime]
    _require(bool(np.all((info_part == 0) | (info_part == 1))), "information/CRC columns must contain only 0 and 1")
    if resolved_spec.filler_bits > 0:
        filler_part = arr[:, k_prime:]
        _require(
            bool(np.all((filler_part == FILLER_BIT) | (filler_part == 0))),
            f"filler columns must contain only FILLER_BIT ({FILLER_BIT}) or 0",
        )

    info_u8 = np.ascontiguousarray(info_part, dtype=np.uint8)
    if n_blocks == 1:
        return RejoinedTransportBlock(
            bits=_frozen_array(info_u8[0], np.uint8),
            spec=resolved_spec,
            cb_crc_valid=(),
            all_cb_crcs_valid=True,
        )

    payloads: list[np.ndarray] = []
    cb_valid: list[bool] = []
    for r in range(n_blocks):
        res = check_crc(info_u8[r], CrcType.CRC24B)
        payloads.append(res.payload)
        cb_valid.append(res.valid)
    return RejoinedTransportBlock(
        bits=_frozen_array(np.concatenate(payloads), np.uint8),
        spec=resolved_spec,
        cb_crc_valid=tuple(cb_valid),
        all_cb_crcs_valid=all(cb_valid),
    )


# ------------------------------------------------------------------ scrambling (TS 38.211 5.2.1, 7.3.1.1)


def pdsch_scrambling_init(rnti: int, n_id: int, codeword: int = 0) -> int:
    """PDSCH scrambling seed c_init = n_RNTI * 2^15 + q * 2^14 + n_ID (TS 38.211 section 7.3.1.1)."""
    n_rnti = _positive_int(rnti, "rnti", 0)
    _require(n_rnti <= MAX_RNTI, f"rnti must be in [0, {MAX_RNTI}], got {n_rnti}")
    q = _positive_int(codeword, "codeword", 0)
    _require(q in (0, 1), f"codeword q must be 0 or 1, got {q}")
    scram_id = _positive_int(n_id, "n_id", 0)
    _require(scram_id <= MAX_SCRAMBLING_ID, f"n_id must be in [0, {MAX_SCRAMBLING_ID}], got {scram_id}")
    return (n_rnti << 15) + (q << 14) + scram_id


def gold_sequence(length: int, c_init: int) -> np.ndarray:
    """Length-31 Gold pseudo-random sequence c(0..length-1) (TS 38.211 section 5.2.1).

    Uses ``N_C = 1600``, ``x1(n+31) = (x1(n+3) + x1(n)) mod 2`` initialized with ``x1(0) = 1``,
    and ``x2(n+31) = (x2(n+3) + x2(n+2) + x2(n+1) + x2(n)) mod 2`` initialized from the 31-bit
    seed ``c_init = sum_{i=0}^{30} x2(i) * 2^i``.
    """
    n_out = _positive_int(length, "length", 1)
    _require(n_out <= MAX_BITS, f"length {n_out} exceeds MAX_BITS ({MAX_BITS})")
    seed = _positive_int(c_init, "c_init", 0)
    _require(seed <= MAX_C_INIT, f"c_init must be a 31-bit unsigned integer (0..{MAX_C_INIT}), got {seed}")

    total = GOLD_SEQUENCE_OFFSET + n_out
    x1 = np.zeros(total, dtype=np.uint8)
    x2 = np.zeros(total, dtype=np.uint8)
    x1[0] = 1
    for i in range(31):
        x2[i] = (seed >> i) & 1

    # Each recurrence tap is at least 28 positions behind (n+31 depends on n..n+3),
    # so 28 elements can be XOR-updated per vectorized slice without data hazards.
    step = 28
    pos = 31
    while pos < total:
        end = min(pos + step, total)
        span = end - pos
        base = pos - 31
        x1[pos:end] = x1[base : base + span] ^ x1[base + 3 : base + 3 + span]
        x2[pos:end] = (
            x2[base : base + span]
            ^ x2[base + 1 : base + 1 + span]
            ^ x2[base + 2 : base + 2 + span]
            ^ x2[base + 3 : base + 3 + span]
        )
        pos = end

    c = x1[GOLD_SEQUENCE_OFFSET:] ^ x2[GOLD_SEQUENCE_OFFSET:]
    return _frozen_array(c, np.uint8)


def scramble_bits(bits, c_init: int) -> np.ndarray:
    """Scramble hard bits b(i) -> (b(i) + c(i)) mod 2 (TS 38.211 section 7.3.1.1)."""
    vec = _as_bit_vector(bits, "bits", min_len=1)
    seq = gold_sequence(int(vec.size), c_init)
    return _frozen_array(vec ^ seq, np.uint8)


def descramble_bits(bits, c_init: int) -> np.ndarray:
    """Descramble hard bits (exact involution inverse of ``scramble_bits``)."""
    return scramble_bits(bits, c_init)


def descramble_llrs(llrs, c_init: int) -> np.ndarray:
    """Descramble soft bit LLRs (positive favours 0): negate LLR where ``c(i) == 1``."""
    vec = _as_llr_vector(llrs, "llrs", min_len=1)
    seq = gold_sequence(int(vec.size), c_init)
    out = np.where(seq == 1, -vec, vec)
    return _frozen_array(out, np.float64)


# --------------------------------------------------------------- bit interleaving (TS 38.212 5.4.2.2)


def interleave_bits(bits, modulation: Modulation | int) -> np.ndarray:
    """LDPC rate-matching bit interleaver (TS 38.212 section 5.4.2.2).

    Writes ``E`` input bits row-by-row into ``Q_m`` rows by ``E / Q_m`` columns and reads
    column-by-column: ``f[i + j * Q_m] = e[i * (E / Q_m) + j]`` for ``0 <= i < Q_m``,
    ``0 <= j < E / Q_m``.
    """
    q_m = _resolve_modulation_order(modulation)
    vec = _as_bit_vector(bits, "bits", min_len=1)
    _require(
        int(vec.size) % q_m == 0,
        f"bit count E ({vec.size}) must be a multiple of modulation order Q_m ({q_m})",
    )
    cols = int(vec.size) // q_m
    out = np.ascontiguousarray(vec.reshape(q_m, cols).T).reshape(vec.size)
    return _frozen_array(out, np.uint8)


def deinterleave_bits(bits, modulation: Modulation | int) -> np.ndarray:
    """Exact hard-bit inverse of ``interleave_bits`` (TS 38.212 section 5.4.2.2)."""
    q_m = _resolve_modulation_order(modulation)
    vec = _as_bit_vector(bits, "bits", min_len=1)
    _require(
        int(vec.size) % q_m == 0,
        f"bit count E ({vec.size}) must be a multiple of modulation order Q_m ({q_m})",
    )
    cols = int(vec.size) // q_m
    out = np.ascontiguousarray(vec.reshape(cols, q_m).T).reshape(vec.size)
    return _frozen_array(out, np.uint8)


def deinterleave_llrs(llrs, modulation: Modulation | int) -> np.ndarray:
    """Exact soft-LLR inverse of ``interleave_bits`` (TS 38.212 section 5.4.2.2)."""
    q_m = _resolve_modulation_order(modulation)
    vec = _as_llr_vector(llrs, "llrs", min_len=1)
    _require(
        int(vec.size) % q_m == 0,
        f"LLR count E ({vec.size}) must be a multiple of modulation order Q_m ({q_m})",
    )
    cols = int(vec.size) // q_m
    out = np.ascontiguousarray(vec.reshape(cols, q_m).T).reshape(vec.size)
    return _frozen_array(out, np.float64)
