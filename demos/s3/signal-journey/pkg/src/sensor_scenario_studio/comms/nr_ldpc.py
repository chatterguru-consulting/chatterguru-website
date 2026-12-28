"""Signal Journey SJ-2 (#2326): 3GPP TS 38.212 section 5.3.2 NR LDPC encoder and parity checker.

Encodes LDPC code blocks for both base graphs (BG1 and BG2) and all 51 lifting sizes of
TS 38.212 Tables 5.3.2-1 to 5.3.2-3, reusing ``CodeBlocks`` from ``comms/nr_link_to_system.py``
and ``FILLER_BIT`` / ``SegmentedCodeBlocks`` from ``comms/nr_coding_chain.py``:

- treats ``<NULL>`` filler bits (``FILLER_BIT = -1``) in positions ``K' .. K-1`` as ``0`` during
  parity calculation and preserves them as ``FILLER_BIT`` in the output circular buffer;
- lifts the base graph via ``P_{i,j} = V_{i,j} mod Z_c`` and computes the ``46 Z_c`` (BG1) or
  ``42 Z_c`` (BG2) parity bits using the exact TS 38.212 dual-diagonal core structure plus the
  direct identity extension;
- drops the first ``2 Z_c`` systematic bits so the output circular buffer has length
  ``N = 66 Z_c`` (BG1) or ``N = 50 Z_c`` (BG2), matching ``CodeBlocks.buffer_bits``;
- provides a direct parity-check syndrome evaluator ``H * c^T mod 2`` for verification.

Not modelled here yet: LDPC decoding (belief propagation / min-sum), circular-buffer bit
selection on actual encoded bit vectors (section 5.4.2.1), and polar coding (SJ-3).

Differs from comms/nr_link_to_system: that module computes code-block dimensions and ideal-code
BLER predictions without encoding actual bit vectors; this module encodes code-block bit vectors
using the exact published parity-check matrices.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): published-standard encoding
algorithm with fictional inputs and no conformance or real-network performance claim.
"""

from __future__ import annotations

import numpy as np

from sensor_scenario_studio.comms.nr_coding_chain import (
    FILLER_BIT,
    SegmentedCodeBlocks,
)
from sensor_scenario_studio.comms.nr_ldpc_tables import (
    base_graph_dimensions,
    base_graph_shifts,
)
from sensor_scenario_studio.comms.nr_link_to_system import CodeBlocks
from sensor_scenario_studio.comms.tr38901_tdl import (
    _frozen_array,
    _require,
)


def _rot_left(vec: np.ndarray, shift: int) -> np.ndarray:
    """Multiply by TS 38.212 circular right-shifted identity matrix I(shift): (I(p) v)_r = v_{(r+p) mod Z}."""
    if shift == 0:
        return vec
    return np.roll(vec, -shift)


def _rot_right(vec: np.ndarray, shift: int) -> np.ndarray:
    """Inverse of ``_rot_left``: multiply by I(shift)^(-1)."""
    if shift == 0:
        return vec
    return np.roll(vec, shift)


def _validate_code_block(code_block, spec: CodeBlocks) -> tuple[np.ndarray, np.ndarray]:
    """Validate a single K-bit code block and return ``(raw_int8, zero_filled_u8)``."""
    _require(isinstance(spec, CodeBlocks), "spec must be a CodeBlocks instance")
    k_prime = spec.info_bits
    k_total = k_prime + spec.filler_bits
    arr = np.asarray(code_block)
    _require(arr.ndim == 1 and arr.size == k_total, f"code_block must be a 1-D array of length {k_total}")
    _require(np.issubdtype(arr.dtype, np.integer) or arr.dtype == np.bool_, "code_block must contain integer bits")

    info = arr[:k_prime]
    _require(bool(np.all((info == 0) | (info == 1))), "information/CRC bits must be 0 or 1")
    if spec.filler_bits > 0:
        filler = arr[k_prime:]
        _require(
            bool(np.all((filler == FILLER_BIT) | (filler == 0))),
            f"filler bits must be FILLER_BIT ({FILLER_BIT}) or 0",
        )

    raw = np.empty(k_total, dtype=np.int8)
    raw[:k_prime] = info.astype(np.int8, copy=False)
    if spec.filler_bits > 0:
        raw[k_prime:] = FILLER_BIT

    zero_filled = np.zeros(k_total, dtype=np.uint8)
    zero_filled[:k_prime] = info.astype(np.uint8, copy=False)
    return raw, zero_filled


def ldpc_parity_bits(code_block, spec: CodeBlocks) -> np.ndarray:
    """Compute the ``M * Z_c`` LDPC parity bits ``w`` for one ``K``-bit code block (TS 38.212 section 5.3.2)."""
    _, u_flat = _validate_code_block(code_block, spec)
    m_rows, _, k_b = base_graph_dimensions(spec.base_graph)
    z_c = spec.lifting_size
    u = u_flat.reshape(k_b, z_c)
    shifts = base_graph_shifts(spec.base_graph, z_c)

    # Accumulate systematic partial syndromes lambda_i = XOR_{j < K_b} I(P_{i,j}) u_j,
    # and record core-parity (cols K_b..K_b+3) shifts directly from the table so any table edit affects encoding.
    lam = np.zeros((m_rows, z_c), dtype=np.uint8)
    core_p0_shifts: dict[int, int] = {}
    ext_core_edges: list[tuple[int, int, int]] = []

    for row, col, shift in shifts:
        if col < k_b:
            lam[row] ^= _rot_left(u[col], shift)
        elif row < 4 and col == k_b:
            core_p0_shifts[row] = shift
        elif row >= 4 and col < k_b + 4:
            ext_core_edges.append((row, col - k_b, shift))

    # Solve the 4x4 dual-diagonal core parity block (rows 0..3, cols K_b..K_b+3):
    # Rows 0 and 3 share the same p0 shift s_a, so XORing rows 0..3 cancels p1, p2, p3 and I(s_a) p0,
    # leaving I(s_b) p0 = lambda_0 ^ lambda_1 ^ lambda_2 ^ lambda_3 (s_b is row 1 for BG1, row 2 for BG2).
    s_a0 = core_p0_shifts[0]
    s_a3 = core_p0_shifts[3]
    s_b = core_p0_shifts[1] if spec.base_graph == 1 else core_p0_shifts[2]
    rhs_p0 = lam[0] ^ lam[1] ^ lam[2] ^ lam[3]

    parity = np.zeros((m_rows, z_c), dtype=np.uint8)
    parity[0] = _rot_right(rhs_p0, s_b)
    parity[1] = lam[0] ^ _rot_left(parity[0], s_a0)
    if spec.base_graph == 1:
        parity[3] = lam[3] ^ _rot_left(parity[0], s_a3)
        parity[2] = lam[2] ^ parity[3]
    else:
        parity[2] = lam[1] ^ parity[1]
        parity[3] = lam[3] ^ _rot_left(parity[0], s_a3)

    # Extended parity blocks (rows 4..M-1): identity matrix in cols K_b+4..K_b+M-1.
    parity[4:] = lam[4:]
    for row, core_idx, shift in ext_core_edges:
        parity[row] ^= _rot_left(parity[core_idx], shift)

    return _frozen_array(parity.reshape(m_rows * z_c), np.uint8)


def ldpc_encode_block(code_block, spec: CodeBlocks) -> np.ndarray:
    """Encode one ``K``-bit code block into the ``N``-bit circular buffer ``d`` (TS 38.212 section 5.3.2).

    Drops the first ``2 * Z_c`` systematic bits, preserves ``<NULL>`` filler positions as
    ``FILLER_BIT`` (``-1``), and appends all ``M * Z_c`` parity bits. Output length equals
    ``spec.buffer_bits`` (``66 * Z_c`` for BG1, ``50 * Z_c`` for BG2).
    """
    raw, _ = _validate_code_block(code_block, spec)
    parity = ldpc_parity_bits(raw, spec)
    z_c = spec.lifting_size
    kept_sys = raw[2 * z_c :]
    out = np.empty(spec.buffer_bits, dtype=np.int8)
    out[: kept_sys.size] = kept_sys
    out[kept_sys.size :] = parity.astype(np.int8, copy=False)
    return _frozen_array(out, np.int8)


def ldpc_encode_code_blocks(
    code_blocks: SegmentedCodeBlocks | np.ndarray,
    spec: CodeBlocks | None = None,
) -> np.ndarray:
    """Encode all ``C`` segmented code blocks into an ``int8`` array of shape ``(C, spec.buffer_bits)``."""
    if isinstance(code_blocks, SegmentedCodeBlocks):
        if spec is not None:
            _require(spec == code_blocks.spec, "spec does not match SegmentedCodeBlocks.spec")
        resolved_spec = code_blocks.spec
        arr = code_blocks.blocks
    else:
        _require(isinstance(spec, CodeBlocks), "spec (CodeBlocks) is required when passing a raw array")
        resolved_spec = spec
        arr = np.asarray(code_blocks)

    k_total = resolved_spec.info_bits + resolved_spec.filler_bits
    _require(
        arr.ndim == 2 and arr.shape == (resolved_spec.n_blocks, k_total),
        f"code_blocks must have shape ({resolved_spec.n_blocks}, {k_total})",
    )
    encoded = np.empty((resolved_spec.n_blocks, resolved_spec.buffer_bits), dtype=np.int8)
    for r in range(resolved_spec.n_blocks):
        encoded[r] = ldpc_encode_block(arr[r], resolved_spec)
    return _frozen_array(encoded, np.int8)


def ldpc_syndrome(full_codeword, base_graph: int, lifting_size: int) -> np.ndarray:
    """Evaluate ``H * c^T mod 2`` on a full ``(K_b + M) * Z_c`` codeword (including the first ``2 * Z_c`` bits)."""
    m_rows, n_cols, _ = base_graph_dimensions(base_graph)
    shifts = base_graph_shifts(base_graph, lifting_size)
    expected_len = n_cols * lifting_size
    arr = np.asarray(full_codeword)
    _require(arr.ndim == 1 and arr.size == expected_len, f"full_codeword must have length {expected_len}")
    _require(np.issubdtype(arr.dtype, np.integer) or arr.dtype == np.bool_, "full_codeword must contain integer bits")
    _require(bool(np.all((arr == 0) | (arr == 1))), "full_codeword must contain only 0 and 1")

    blocks = np.ascontiguousarray(arr, dtype=np.uint8).reshape(n_cols, lifting_size)
    syndrome = np.zeros((m_rows, lifting_size), dtype=np.uint8)
    for row, col, shift in shifts:
        syndrome[row] ^= _rot_left(blocks[col], shift)
    return _frozen_array(syndrome.reshape(m_rows * lifting_size), np.uint8)


def ldpc_check_codeword(code_block, encoded_buffer, spec: CodeBlocks) -> bool:
    """Return ``True`` iff reconstructing ``[code_block[:2*Z_c], encoded_buffer]`` satisfies all parity checks."""
    _, u_zero = _validate_code_block(code_block, spec)
    buf = np.asarray(encoded_buffer)
    _require(
        buf.ndim == 1 and buf.size == spec.buffer_bits,
        f"encoded_buffer must have length {spec.buffer_bits}",
    )
    _require(np.issubdtype(buf.dtype, np.integer) or buf.dtype == np.bool_, "encoded_buffer must contain integer bits")
    z_c = spec.lifting_size
    k_total = spec.info_bits + spec.filler_bits
    kept_len = k_total - 2 * z_c
    # Verify kept systematic/filler section matches the input code_block and parity bits are binary.
    filler_start = spec.info_bits - 2 * z_c
    _require(bool(np.all((buf[:filler_start] == 0) | (buf[:filler_start] == 1))), "systematic bits must be 0 or 1")
    if spec.filler_bits > 0:
        _require(
            bool(np.all((buf[filler_start:kept_len] == FILLER_BIT) | (buf[filler_start:kept_len] == 0))),
            f"filler positions must contain FILLER_BIT ({FILLER_BIT}) or 0",
        )
    _require(bool(np.all((buf[kept_len:] == 0) | (buf[kept_len:] == 1))), "parity bits must be 0 or 1")

    full = np.zeros(spec.buffer_bits + 2 * z_c, dtype=np.uint8)
    full[: 2 * z_c] = u_zero[: 2 * z_c]
    full[2 * z_c : spec.info_bits] = buf[:filler_start].astype(np.uint8, copy=False)
    full[k_total:] = buf[kept_len:].astype(np.uint8, copy=False)
    return bool(np.all(ldpc_syndrome(full, spec.base_graph, z_c) == 0))
