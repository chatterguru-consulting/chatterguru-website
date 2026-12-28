"""Signal Journey SJ-3 and SJ-4 (#2326): 3GPP TS 38.212 DCI formats 1_0 and 0_0 (C-RNTI) and TS 38.214 RIV.

Packs and unpacks downlink control information (DCI) format 1_0 with CRC scrambled by C-RNTI
field by field directly from the published 3GPP standards:

- **3GPP TS 38.212 V18.9.0 (2026-12), Release 18**, Clause 7.3.1 (MSB-first field bit mapping
  and 12-bit minimum payload zero-padding) and Clause 7.3.1.2.1 (Format 1_0 with CRC scrambled
  by C-RNTI, Table 7.3.1.1.1-2 redundancy version, Table 7.3.1.2.2-5 VRB-to-PRB mapping);
- **3GPP TS 38.214 V20.0.0 (2026-12)**, Clause 5.1.2.2.2 (downlink resource allocation type 1
  Resource Indication Value, RIV, mapping contiguous resource blocks ``(rb_start, n_rbs)`` to
  an integer and back).

``DciFormat0_0`` is the uplink grant: TS 38.212 V17.5.0 clause 7.3.1.1.1, padded to the size of format 1_0 (clause 7.3.1.0),
so a receiver tells the two apart by their first bit. Its RIV (TS 38.214 V17.5.0 clause 6.1.2.2.2) is the downlink's
formula. It cannot ask for 256QAM (clause 6.1.4.1).

Reuses:
- ``comms/nr_polar.py`` (``encode_pdcch_dci``, ``decode_pdcch_dci``, ``PolarDciDecodeResult``)
  for polar channel coding, CRC24C + C-RNTI masking, rate matching and CA-SCL decoding;
- ``comms/nr_link_to_system.py`` (``MCS_TABLE_64QAM``, ``MCS_TABLE_256QAM``, ``CodingScheme``)
  for MCS index lookup without duplicating any table;
- ``comms/nr_ofdm_phy.py`` (``MAX_RB``) for the NR carrier resource-block limit (275).

Not modelled here: PDCCH order random-access interpretation when FDRA is all ones (explicitly
rejected when unpacking a PDSCH scheduling grant), DCI formats 0_1/0_2/1_1/1_2/1_3, frequency hopping,
shared spectrum and the supplementary uplink in format 0_0, CSS-to-USS
RIV scaling factor ``K`` when active BWP differs from initial BWP, and blind search-space
decoding across multiple candidate DCI sizes.

Differs from comms/nr_polar: ``nr_polar`` encodes and decodes arbitrary DCI bit payloads over
the polar channel; this module defines the structured TS 38.212 format 1_0 fields and TS 38.214
RIV carried inside that payload.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): published-standard bit layouts
with fictional scheduling grants and no conformance or real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from sensor_scenario_studio.comms.nr_link_to_system import (
    MCS_TABLE_64QAM,
    MCS_TABLE_64QAM_SPREAD,
    MCS_TABLE_256QAM,
    CodingScheme,
)
from sensor_scenario_studio.comms.nr_ofdm_phy import MAX_RB
from sensor_scenario_studio.comms.nr_polar import (
    MAX_DCI_PAYLOAD_BITS,
    MAX_RNTI,
    PolarCodeSpec,
    PolarDciDecodeResult,
    decode_pdcch_dci,
    encode_pdcch_dci,
)
from sensor_scenario_studio.comms.tr38901_tdl import _frozen_array, _positive_int, _require


# TS 38.212 section 7.3.1: minimum DCI payload size before CRC24C attachment.
MIN_DCI_PAYLOAD_BITS = 12
DCI_FORMAT_1_0_DL_IDENTIFIER = 1

# TS 38.212 section 7.3.1.2.1 fixed field bit widths for DCI format 1_0 with C-RNTI
# (in standard transmission order, with FDRA width determined by N_RB^(DL,BWP)).
DCI_1_0_IDENTIFIER_BITS = 1
DCI_1_0_TDRA_BITS = 4
DCI_1_0_VRB_TO_PRB_BITS = 1
DCI_1_0_MCS_BITS = 5
DCI_1_0_NDI_BITS = 1
DCI_1_0_RV_BITS = 2
DCI_1_0_HARQ_PROCESS_BITS = 4
DCI_1_0_DAI_BITS = 2
DCI_1_0_TPC_PUCCH_BITS = 2
DCI_1_0_PUCCH_RESOURCE_BITS = 3
DCI_1_0_HARQ_TIMING_BITS = 3
DCI_1_0_CHANNEL_ACCESS_CP_EXT_BITS = 2
DCI_1_0_RESERVED_BITS = 2

# Sum of mandatory fixed-width fields (excluding variable-width FDRA and optional 2-bit tail fields).
DCI_1_0_FIXED_BITS = (
    DCI_1_0_IDENTIFIER_BITS
    + DCI_1_0_TDRA_BITS
    + DCI_1_0_VRB_TO_PRB_BITS
    + DCI_1_0_MCS_BITS
    + DCI_1_0_NDI_BITS
    + DCI_1_0_RV_BITS
    + DCI_1_0_HARQ_PROCESS_BITS
    + DCI_1_0_DAI_BITS
    + DCI_1_0_TPC_PUCCH_BITS
    + DCI_1_0_PUCCH_RESOURCE_BITS
    + DCI_1_0_HARQ_TIMING_BITS
)  # 28 bits

_MCS_TABLES: dict[str, tuple[CodingScheme, ...]] = {
    "64QAM": MCS_TABLE_64QAM,
    "256QAM": MCS_TABLE_256QAM,
    "64QAM spread": MCS_TABLE_64QAM_SPREAD,
}


# ---------------------------------------------------------------------------- internal helpers


def _uint_field(value: int, name: str, width_bits: int) -> int:
    val = _positive_int(value, name, 0)
    max_val = (1 << width_bits) - 1
    _require(val <= max_val, f"{name} must be in [0, {max_val}] ({width_bits} bits), got {val}")
    return val


def _check_bwp_rb(n_bwp_rb: int) -> int:
    n = _positive_int(n_bwp_rb, "n_bwp_rb", 1)
    _require(n <= MAX_RB, f"n_bwp_rb must be in [1, {MAX_RB}], got {n}")
    return n


def _int_to_msb_bits(value: int, width: int) -> list[int]:
    """Encode unsigned integer ``value`` into ``width`` bits, MSB first (TS 38.212 section 7.3.1)."""
    return [(value >> (width - 1 - idx)) & 1 for idx in range(width)]


def _msb_bits_to_int(bits: np.ndarray) -> int:
    """Decode MSB-first bit slice to an unsigned integer."""
    acc = 0
    for bit in bits:
        acc = (acc << 1) | int(bit)
    return acc


def _as_bit_vector(bits, name: str) -> np.ndarray:
    arr = np.asarray(bits)
    _require(arr.ndim == 1, f"{name} must be a 1-D bit vector")
    _require(arr.size >= 1, f"{name} must not be empty")
    _require(arr.dtype != bool, f"{name} must use integer 0/1 values, not bool")
    _require(np.issubdtype(arr.dtype, np.integer), f"{name} must have an integer dtype")
    _require(bool(np.all((arr == 0) | (arr == 1))), f"{name} must contain only 0 and 1")
    return arr.astype(np.uint8, copy=True)


# ------------------------------------------- 1. TS 38.214 5.1.2.2.2 Resource Indication Value (RIV)


def max_riv(n_bwp_rb: int) -> int:
    """Largest valid type-1 RIV for a bandwidth part of ``n_bwp_rb`` PRBs: ``N*(N+1)/2 - 1``."""
    n = _check_bwp_rb(n_bwp_rb)
    return (n * (n + 1)) // 2 - 1


def fdra_bit_width(n_bwp_rb: int) -> int:
    """FDRA bit width for DCI format 1_0: ``ceil(log2(N*(N+1)/2))`` (TS 38.212 section 7.3.1.2.1)."""
    n = _check_bwp_rb(n_bwp_rb)
    n_combinations = (n * (n + 1)) // 2
    return (n_combinations - 1).bit_length()


def rb_allocation_to_riv(rb_start: int, n_rbs: int, n_bwp_rb: int) -> int:
    """Convert contiguous PRB allocation ``(rb_start, n_rbs)`` to RIV (TS 38.214 section 5.1.2.2.2).

    - ``0 <= rb_start < n_bwp_rb``
    - ``1 <= n_rbs <= n_bwp_rb - rb_start``
    """
    n = _check_bwp_rb(n_bwp_rb)
    start = _positive_int(rb_start, "rb_start", 0)
    length = _positive_int(n_rbs, "n_rbs", 1)
    _require(start < n, f"rb_start ({start}) must be less than n_bwp_rb ({n})")
    _require(
        start + length <= n,
        f"allocation rb_start={start}, n_rbs={length} exceeds n_bwp_rb={n}",
    )
    if (length - 1) <= (n // 2):
        return n * (length - 1) + start
    return n * (n - length + 1) + (n - 1 - start)


def riv_to_rb_allocation(riv: int, n_bwp_rb: int) -> tuple[int, int]:
    """Invert TS 38.214 section 5.1.2.2.2 RIV back to ``(rb_start, n_rbs)``."""
    n = _check_bwp_rb(n_bwp_rb)
    val = _positive_int(riv, "riv", 0)
    upper = max_riv(n)
    if val > upper:
        width = fdra_bit_width(n)
        if width > 0 and val == (1 << width) - 1:
            raise ValueError(
                f"riv={val} is all ones for n_bwp_rb={n} (PDCCH order for random access per TS 38.212 7.3.1.2.1, "
                f"not a PDSCH allocation; valid PDSCH RIV range is 0..{upper})"
            )
        raise ValueError(f"riv ({val}) exceeds maximum valid RIV ({upper}) for n_bwp_rb={n}")
    q, r = divmod(val, n)
    if r + q < n:
        return r, q + 1
    return n - 1 - r, n - q + 1


# -------------------------------------------------------------- 2. TS 38.214 MCS lookup (no table copy)


def lookup_mcs(mcs_index: int, mcs_table: str = "64QAM") -> CodingScheme | None:
    """Resolve a 5-bit DCI ``mcs_index`` against ``nr_link_to_system`` MCS tables.

    Returns the matching ``CodingScheme`` from ``MCS_TABLE_64QAM`` (TS 38.214 Table 5.1.3.1-1,
    indices 0..28), ``MCS_TABLE_256QAM`` (Table 5.1.3.1-2, indices 0..27) or, as "64QAM spread",
    ``MCS_TABLE_64QAM_SPREAD`` (Table 6.1.4.1-1, indices 0..27). Returns ``None``
    for the standard's retransmission-only reserved indices (29..31 for 64QAM; 28..31 for the others).
    """
    idx = _uint_field(mcs_index, "mcs_index", DCI_1_0_MCS_BITS)
    _require(
        isinstance(mcs_table, str) and mcs_table in _MCS_TABLES,
        f"mcs_table must be one of {tuple(_MCS_TABLES)}, got {mcs_table!r}",
    )
    table = _MCS_TABLES[mcs_table]
    if idx < len(table):
        return table[idx]
    return None


# -------------------------------------------------------- 3. TS 38.212 7.3.1 padding & DCI format 1_0


def pad_dci_payload(bits, *, target_bits: int | None = None) -> np.ndarray:
    """Append trailing zeros per TS 38.212 section 7.3.1 (minimum 12 bits) and optional size alignment.

    If ``len(bits) < 12``, zeros are appended until the length is 12. If ``target_bits`` is given,
    zeros are appended until ``target_bits`` (which must be at least ``max(len(bits), 12)`` and at
    most ``MAX_DCI_PAYLOAD_BITS = 140``).
    """
    vec = _as_bit_vector(bits, "bits")
    _require(
        int(vec.size) <= MAX_DCI_PAYLOAD_BITS,
        f"DCI payload length ({vec.size}) exceeds MAX_DCI_PAYLOAD_BITS ({MAX_DCI_PAYLOAD_BITS})",
    )
    desired = max(int(vec.size), MIN_DCI_PAYLOAD_BITS)
    if target_bits is not None:
        tgt = _positive_int(target_bits, "target_bits", MIN_DCI_PAYLOAD_BITS)
        _require(
            tgt <= MAX_DCI_PAYLOAD_BITS,
            f"target_bits ({tgt}) exceeds MAX_DCI_PAYLOAD_BITS ({MAX_DCI_PAYLOAD_BITS})",
        )
        _require(
            tgt >= int(vec.size),
            f"target_bits ({tgt}) is smaller than payload length ({vec.size})",
        )
        desired = tgt
    if int(vec.size) == desired:
        return _frozen_array(vec, np.uint8)
    padded = np.zeros(desired, dtype=np.uint8)
    padded[: vec.size] = vec
    return _frozen_array(padded, np.uint8)


def dci_1_0_payload_length(
    n_bwp_rb: int,
    *,
    include_channel_access_cp_ext: bool = False,
    include_reserved_bits: bool = False,
) -> int:
    """Total unpadded payload bit length of DCI format 1_0 (C-RNTI) per TS 38.212 section 7.3.1.2.1."""
    _require(
        isinstance(include_channel_access_cp_ext, bool),
        "include_channel_access_cp_ext must be a bool",
    )
    _require(
        isinstance(include_reserved_bits, bool),
        "include_reserved_bits must be a bool",
    )
    _require(
        not (include_channel_access_cp_ext and include_reserved_bits),
        "TS 38.212 7.3.1.2.1 reserved_bits (2 bits) is present only when channel_access_cp_ext is 0 bits",
    )
    length = DCI_1_0_FIXED_BITS + fdra_bit_width(n_bwp_rb)
    if include_channel_access_cp_ext:
        length += DCI_1_0_CHANNEL_ACCESS_CP_EXT_BITS
    if include_reserved_bits:
        length += DCI_1_0_RESERVED_BITS
    return max(length, MIN_DCI_PAYLOAD_BITS)


@dataclass(frozen=True)
class DciFieldSpan:
    """One packed bit field inside a DCI format 1_0 payload (TS 38.212 section 7.3.1 order)."""

    name: str
    start_bit: int
    width: int
    value: int
    bits: str


@dataclass(frozen=True)
class DciFormat1_0:
    """Downlink scheduling grant in DCI format 1_0 with CRC scrambled by C-RNTI (TS 38.212 7.3.1.2.1).

    Field order follows TS 38.212 section 7.3.1.2.1 verbatim:
    1. Identifier for DCI formats (1 bit, always 1 for DL)
    2. Frequency domain resource assignment (RIV encoding ``rb_start`` and ``n_rbs``)
    3. Time domain resource assignment (4 bits, 0..15)
    4. VRB-to-PRB mapping (1 bit: 0 non-interleaved, 1 interleaved)
    5. Modulation and coding scheme (5 bits, 0..31)
    6. New data indicator (1 bit, 0..1)
    7. Redundancy version (2 bits, 0..3)
    8. HARQ process number (4 bits, 0..15)
    9. Downlink assignment index (2 bits, 0..3)
    10. TPC command for scheduled PUCCH (2 bits, 0..3)
    11. PUCCH resource indicator (3 bits, 0..7)
    12. PDSCH-to-HARQ_feedback timing indicator (3 bits, 0..7)
    13. Optional ChannelAccess-CPext (2 bits, shared spectrum FR1 / FR2-2) or
        Reserved bits (2 bits, FR2-2 CSS when ChannelAccess-CPext is absent)
    """

    rb_start: int
    n_rbs: int
    time_domain_assignment: int = 0
    vrb_to_prb_mapping: int = 0
    mcs_index: int = 0
    new_data_indicator: int = 0
    redundancy_version: int = 0
    harq_process_number: int = 0
    downlink_assignment_index: int = 0
    tpc_pucch: int = 0
    pucch_resource_indicator: int = 0
    pdsch_to_harq_timing_indicator: int = 0
    identifier: int = DCI_FORMAT_1_0_DL_IDENTIFIER
    channel_access_cp_ext: int | None = None
    reserved_bits: int | None = None

    def __post_init__(self) -> None:
        ident = _uint_field(self.identifier, "identifier", DCI_1_0_IDENTIFIER_BITS)
        _require(
            ident == DCI_FORMAT_1_0_DL_IDENTIFIER,
            f"DCI format 1_0 identifier must be {DCI_FORMAT_1_0_DL_IDENTIFIER} (DL), got {ident}",
        )
        rb_start = _positive_int(self.rb_start, "rb_start", 0)
        n_rbs = _positive_int(self.n_rbs, "n_rbs", 1)
        _require(rb_start < MAX_RB, f"rb_start ({rb_start}) must be below MAX_RB ({MAX_RB})")
        _require(rb_start + n_rbs <= MAX_RB, f"rb_start + n_rbs ({rb_start + n_rbs}) exceeds MAX_RB ({MAX_RB})")

        tdra = _uint_field(self.time_domain_assignment, "time_domain_assignment", DCI_1_0_TDRA_BITS)
        vrb = _uint_field(self.vrb_to_prb_mapping, "vrb_to_prb_mapping", DCI_1_0_VRB_TO_PRB_BITS)
        mcs = _uint_field(self.mcs_index, "mcs_index", DCI_1_0_MCS_BITS)
        ndi = _uint_field(self.new_data_indicator, "new_data_indicator", DCI_1_0_NDI_BITS)
        rv = _uint_field(self.redundancy_version, "redundancy_version", DCI_1_0_RV_BITS)
        harq = _uint_field(self.harq_process_number, "harq_process_number", DCI_1_0_HARQ_PROCESS_BITS)
        dai = _uint_field(self.downlink_assignment_index, "downlink_assignment_index", DCI_1_0_DAI_BITS)
        tpc = _uint_field(self.tpc_pucch, "tpc_pucch", DCI_1_0_TPC_PUCCH_BITS)
        pri = _uint_field(self.pucch_resource_indicator, "pucch_resource_indicator", DCI_1_0_PUCCH_RESOURCE_BITS)
        k1 = _uint_field(
            self.pdsch_to_harq_timing_indicator,
            "pdsch_to_harq_timing_indicator",
            DCI_1_0_HARQ_TIMING_BITS,
        )

        ch_acc = None
        if self.channel_access_cp_ext is not None:
            ch_acc = _uint_field(
                self.channel_access_cp_ext,
                "channel_access_cp_ext",
                DCI_1_0_CHANNEL_ACCESS_CP_EXT_BITS,
            )
        rsv = None
        if self.reserved_bits is not None:
            rsv = _uint_field(self.reserved_bits, "reserved_bits", DCI_1_0_RESERVED_BITS)
        _require(
            not (ch_acc is not None and rsv is not None),
            "channel_access_cp_ext and reserved_bits cannot both be present in DCI format 1_0 (TS 38.212 7.3.1.2.1)",
        )

        for field_name, val in (
            ("identifier", ident),
            ("rb_start", rb_start),
            ("n_rbs", n_rbs),
            ("time_domain_assignment", tdra),
            ("vrb_to_prb_mapping", vrb),
            ("mcs_index", mcs),
            ("new_data_indicator", ndi),
            ("redundancy_version", rv),
            ("harq_process_number", harq),
            ("downlink_assignment_index", dai),
            ("tpc_pucch", tpc),
            ("pucch_resource_indicator", pri),
            ("pdsch_to_harq_timing_indicator", k1),
            ("channel_access_cp_ext", ch_acc),
            ("reserved_bits", rsv),
        ):
            object.__setattr__(self, field_name, val)

    def coding_scheme(self, mcs_table: str = "64QAM") -> CodingScheme | None:
        """Resolve ``mcs_index`` using ``nr_link_to_system`` MCS tables (``None`` if reserved)."""
        return lookup_mcs(self.mcs_index, mcs_table=mcs_table)

    @property
    def vrb_to_prb_label(self) -> str:
        """TS 38.212 Table 7.3.1.2.2-5 mapping name."""
        return "interleaved" if self.vrb_to_prb_mapping == 1 else "non-interleaved"


def describe_dci_1_0_fields(dci: DciFormat1_0, n_bwp_rb: int) -> tuple[DciFieldSpan, ...]:
    """Return every packed bit field in TS 38.212 section 7.3.1.2.1 order with offsets and bits."""
    _require(isinstance(dci, DciFormat1_0), "dci must be a DciFormat1_0 instance")
    n = _check_bwp_rb(n_bwp_rb)
    riv = rb_allocation_to_riv(dci.rb_start, dci.n_rbs, n)
    fdra_w = fdra_bit_width(n)

    raw_fields: list[tuple[str, int, int]] = [
        ("identifier", DCI_1_0_IDENTIFIER_BITS, dci.identifier),
        ("frequency_domain_assignment", fdra_w, riv),
        ("time_domain_assignment", DCI_1_0_TDRA_BITS, dci.time_domain_assignment),
        ("vrb_to_prb_mapping", DCI_1_0_VRB_TO_PRB_BITS, dci.vrb_to_prb_mapping),
        ("mcs_index", DCI_1_0_MCS_BITS, dci.mcs_index),
        ("new_data_indicator", DCI_1_0_NDI_BITS, dci.new_data_indicator),
        ("redundancy_version", DCI_1_0_RV_BITS, dci.redundancy_version),
        ("harq_process_number", DCI_1_0_HARQ_PROCESS_BITS, dci.harq_process_number),
        ("downlink_assignment_index", DCI_1_0_DAI_BITS, dci.downlink_assignment_index),
        ("tpc_pucch", DCI_1_0_TPC_PUCCH_BITS, dci.tpc_pucch),
        ("pucch_resource_indicator", DCI_1_0_PUCCH_RESOURCE_BITS, dci.pucch_resource_indicator),
        ("pdsch_to_harq_timing_indicator", DCI_1_0_HARQ_TIMING_BITS, dci.pdsch_to_harq_timing_indicator),
    ]
    if dci.channel_access_cp_ext is not None:
        raw_fields.append(
            ("channel_access_cp_ext", DCI_1_0_CHANNEL_ACCESS_CP_EXT_BITS, dci.channel_access_cp_ext)
        )
    if dci.reserved_bits is not None:
        raw_fields.append(("reserved_bits", DCI_1_0_RESERVED_BITS, dci.reserved_bits))

    spans: list[DciFieldSpan] = []
    pos = 0
    for name, width, val in raw_fields:
        bit_str = "".join(str(b) for b in _int_to_msb_bits(val, width))
        spans.append(DciFieldSpan(name=name, start_bit=pos, width=width, value=val, bits=bit_str))
        pos += width
    return tuple(spans)


def pack_dci_1_0(
    dci: DciFormat1_0,
    n_bwp_rb: int,
    *,
    target_bits: int | None = None,
) -> np.ndarray:
    """Pack ``DciFormat1_0`` into an MSB-first bit array per TS 38.212 sections 7.3.1 and 7.3.1.2.1."""
    spans = describe_dci_1_0_fields(dci, n_bwp_rb)
    bits_list: list[int] = []
    for span in spans:
        bits_list.extend(_int_to_msb_bits(span.value, span.width))
    return pad_dci_payload(np.array(bits_list, dtype=np.uint8), target_bits=target_bits)


def unpack_dci_1_0(
    bits,
    n_bwp_rb: int,
    *,
    include_channel_access_cp_ext: bool = False,
    include_reserved_bits: bool = False,
    allow_zero_padding: bool = False,
) -> DciFormat1_0:
    """Unpack a DCI format 1_0 (C-RNTI) bit vector back into ``DciFormat1_0``.

    Rejects wrong lengths, non-zero trailing padding bits (when ``allow_zero_padding=True``),
    wrong format identifier (``identifier != 1``), and invalid or all-ones (PDCCH-order) RIVs.
    """
    vec = _as_bit_vector(bits, "bits")
    expected = dci_1_0_payload_length(
        n_bwp_rb,
        include_channel_access_cp_ext=include_channel_access_cp_ext,
        include_reserved_bits=include_reserved_bits,
    )
    if allow_zero_padding:
        _require(
            int(vec.size) >= expected,
            f"DCI format 1_0 bit length ({vec.size}) is shorter than required {expected} bits for n_bwp_rb={n_bwp_rb}",
        )
        _require(
            int(vec.size) <= MAX_DCI_PAYLOAD_BITS,
            f"DCI format 1_0 bit length ({vec.size}) exceeds MAX_DCI_PAYLOAD_BITS ({MAX_DCI_PAYLOAD_BITS})",
        )
        trailing = vec[expected:]
        _require(
            int(np.sum(trailing)) == 0,
            "trailing DCI size-alignment padding bits must be zero (TS 38.212 section 7.3.1)",
        )
    else:
        _require(
            int(vec.size) == expected,
            f"DCI format 1_0 bit length must be {expected} for n_bwp_rb={n_bwp_rb}, got {vec.size}",
        )

    pos = 0

    def take(width: int) -> int:
        nonlocal pos
        val = _msb_bits_to_int(vec[pos : pos + width])
        pos += width
        return val

    identifier = take(DCI_1_0_IDENTIFIER_BITS)
    _require(
        identifier == DCI_FORMAT_1_0_DL_IDENTIFIER,
        f"expected DL DCI format 1_0 identifier 1 at bit 0, got {identifier}",
    )
    fdra_w = fdra_bit_width(n_bwp_rb)
    riv = take(fdra_w)
    rb_start, n_rbs = riv_to_rb_allocation(riv, n_bwp_rb)
    tdra = take(DCI_1_0_TDRA_BITS)
    vrb_to_prb = take(DCI_1_0_VRB_TO_PRB_BITS)
    mcs_index = take(DCI_1_0_MCS_BITS)
    ndi = take(DCI_1_0_NDI_BITS)
    rv = take(DCI_1_0_RV_BITS)
    harq = take(DCI_1_0_HARQ_PROCESS_BITS)
    dai = take(DCI_1_0_DAI_BITS)
    tpc = take(DCI_1_0_TPC_PUCCH_BITS)
    pri = take(DCI_1_0_PUCCH_RESOURCE_BITS)
    k1 = take(DCI_1_0_HARQ_TIMING_BITS)
    ch_acc = take(DCI_1_0_CHANNEL_ACCESS_CP_EXT_BITS) if include_channel_access_cp_ext else None
    rsv = take(DCI_1_0_RESERVED_BITS) if include_reserved_bits else None

    return DciFormat1_0(
        rb_start=rb_start,
        n_rbs=n_rbs,
        time_domain_assignment=tdra,
        vrb_to_prb_mapping=vrb_to_prb,
        mcs_index=mcs_index,
        new_data_indicator=ndi,
        redundancy_version=rv,
        harq_process_number=harq,
        downlink_assignment_index=dai,
        tpc_pucch=tpc,
        pucch_resource_indicator=pri,
        pdsch_to_harq_timing_indicator=k1,
        identifier=identifier,
        channel_access_cp_ext=ch_acc,
        reserved_bits=rsv,
    )


# ------------------------------------------- 4. End-to-end PDCCH polar coding bridge (reuses nr_polar)


@dataclass(frozen=True)
class Dci1_0DecodeResult:
    """Receiver-side DCI format 1_0 or 0_0 decode outcome via ``comms/nr_polar.decode_pdcch_dci``."""

    dci: "DciFormat1_0 | DciFormat0_0 | None"
    valid: bool
    lost: bool
    c_rnti: int
    polar_result: PolarDciDecodeResult
    reason: str | None = None


def encode_dci_1_0(
    dci: DciFormat1_0,
    n_bwp_rb: int,
    output_bits: int,
    *,
    c_rnti: int,
    n_id: int | None = None,
    scramble_rnti: int = 0,
    target_bits: int | None = None,
) -> tuple[np.ndarray, PolarCodeSpec]:
    """Pack ``DciFormat1_0`` and polar-encode it with C-RNTI CRC masking via ``nr_polar.encode_pdcch_dci``."""
    rnti_val = _positive_int(c_rnti, "c_rnti", 0)
    _require(rnti_val <= MAX_RNTI, f"c_rnti must be in [0, {MAX_RNTI}], got {rnti_val}")
    payload = pack_dci_1_0(dci, n_bwp_rb, target_bits=target_bits)
    return encode_pdcch_dci(
        payload,
        output_bits,
        rnti=rnti_val,
        n_id=n_id,
        scramble_rnti=scramble_rnti,
    )


def decode_dci_1_0(
    llrs,
    n_bwp_rb: int,
    *,
    c_rnti: int,
    list_size: int = 8,
    n_id: int | None = None,
    scramble_rnti: int = 0,
    include_channel_access_cp_ext: bool = False,
    include_reserved_bits: bool = False,
    payload_length: int | None = None,
) -> Dci1_0DecodeResult:
    """Polar-decode PDCCH LLRs via ``nr_polar.decode_pdcch_dci`` and unpack ``DciFormat1_0``.

    Returns ``valid=False, lost=True, dci=None`` whenever the polar CRC24C + C-RNTI check fails,
    the control channel is withheld/zero-energy, or the decoded payload is not a valid PDSCH
    DCI format 1_0 message.
    """
    rnti_val = _positive_int(c_rnti, "c_rnti", 0)
    _require(rnti_val <= MAX_RNTI, f"c_rnti must be in [0, {MAX_RNTI}], got {rnti_val}")
    expected_len = dci_1_0_payload_length(
        n_bwp_rb,
        include_channel_access_cp_ext=include_channel_access_cp_ext,
        include_reserved_bits=include_reserved_bits,
    )
    if payload_length is None:
        a_len = expected_len
        allow_pad = False
    else:
        a_len = _positive_int(payload_length, "payload_length", expected_len)
        _require(
            a_len <= MAX_DCI_PAYLOAD_BITS,
            f"payload_length ({a_len}) exceeds MAX_DCI_PAYLOAD_BITS ({MAX_DCI_PAYLOAD_BITS})",
        )
        allow_pad = a_len > expected_len

    polar_res = decode_pdcch_dci(
        llrs,
        a_len,
        rnti=rnti_val,
        list_size=list_size,
        n_id=n_id,
        scramble_rnti=scramble_rnti,
    )
    if polar_res.lost or polar_res.payload is None:
        return Dci1_0DecodeResult(
            dci=None,
            valid=False,
            lost=True,
            c_rnti=rnti_val,
            polar_result=polar_res,
            reason="control message lost or C-RNTI CRC24C check failed",
        )

    try:
        dci = unpack_dci_1_0(
            polar_res.payload,
            n_bwp_rb,
            include_channel_access_cp_ext=include_channel_access_cp_ext,
            include_reserved_bits=include_reserved_bits,
            allow_zero_padding=allow_pad,
        )
    except ValueError as exc:
        return Dci1_0DecodeResult(
            dci=None,
            valid=False,
            lost=True,
            c_rnti=rnti_val,
            polar_result=polar_res,
            reason=str(exc),
        )

    return Dci1_0DecodeResult(
        dci=dci,
        valid=True,
        lost=False,
        c_rnti=rnti_val,
        polar_result=polar_res,
        reason=None,
    )


# ------------------------------------------------------ 5. TS 38.212 7.3.1.1.1 DCI format 0_0, the uplink grant


@dataclass(frozen=True)
class DciFormat0_0:
    """Uplink scheduling grant with CRC scrambled by C-RNTI. Fields in the order they are sent, after the identifier 0."""

    rb_start: int
    n_rbs: int
    time_domain_assignment: int = 0
    mcs_index: int = 0
    new_data_indicator: int = 0
    redundancy_version: int = 0
    harq_process_number: int = 0
    tpc_pusch: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "rb_start", _positive_int(self.rb_start, "rb_start", 0))
        object.__setattr__(self, "n_rbs", _positive_int(self.n_rbs, "n_rbs", 1))
        for name, width in _DCI_0_0_FIELDS:
            if name is not None:
                object.__setattr__(self, name, _uint_field(getattr(self, name), name, width))


# (field, bits) after the identifier and the RIV. None is the frequency hopping flag: hopping is not modelled, so always 0.
_DCI_0_0_FIELDS = (
    ("time_domain_assignment", 4), (None, 1), ("mcs_index", 5), ("new_data_indicator", 1), ("redundancy_version", 2),
    ("harq_process_number", 4), ("tpc_pusch", 2),
)


def pack_dci_0_0(dci: DciFormat0_0, n_bwp_rb: int) -> np.ndarray:
    """Bits of ``dci``, padded with zeros to the size of format 1_0."""
    _require(isinstance(dci, DciFormat0_0), "dci must be a DciFormat0_0")
    bits = [0, *_int_to_msb_bits(rb_allocation_to_riv(dci.rb_start, dci.n_rbs, n_bwp_rb), fdra_bit_width(n_bwp_rb))]
    for name, width in _DCI_0_0_FIELDS:
        bits += _int_to_msb_bits(0 if name is None else getattr(dci, name), width)
    return pad_dci_payload(np.array(bits, dtype=np.uint8), target_bits=dci_1_0_payload_length(n_bwp_rb))


def unpack_dci_0_0(bits, n_bwp_rb: int) -> DciFormat0_0:
    """Inverse of ``pack_dci_0_0``. Refuses a downlink identifier, hopping, an invalid RIV and padding that is not zero."""
    vec, size = _as_bit_vector(bits, "bits"), dci_1_0_payload_length(n_bwp_rb)
    _require(vec.size == size, f"DCI format 0_0 must have {size} bits for n_bwp_rb={n_bwp_rb}, got {vec.size}")
    _require(vec[0] == 0, "expected the uplink identifier 0 at bit 0")
    position = 1 + fdra_bit_width(n_bwp_rb)
    rb_start, n_rbs = riv_to_rb_allocation(_msb_bits_to_int(vec[1:position]), n_bwp_rb)
    values = {}
    for name, width in _DCI_0_0_FIELDS:
        values[name] = _msb_bits_to_int(vec[position : position + width])
        position += width
    _require(values.pop(None) == 0, "frequency hopping is not modelled")
    _require(not vec[position:].any(), "the padding bits must be zero")
    return DciFormat0_0(rb_start=rb_start, n_rbs=n_rbs, **values)


def encode_dci_0_0(
    dci: DciFormat0_0, n_bwp_rb: int, output_bits: int, *, c_rnti: int, n_id: int | None = None
) -> tuple[np.ndarray, PolarCodeSpec]:
    """Pack ``dci`` and polar-encode it, with its CRC masked by the C-RNTI."""
    return encode_pdcch_dci(pack_dci_0_0(dci, n_bwp_rb), output_bits, rnti=c_rnti, n_id=n_id)


def decode_dci_0_0(llrs, n_bwp_rb: int, *, c_rnti: int, n_id: int | None = None) -> Dci1_0DecodeResult:
    """Read an uplink grant. ``lost`` when the check fails, nothing was sent, or the message is not a format 0_0 grant."""
    heard = decode_pdcch_dci(llrs, dci_1_0_payload_length(n_bwp_rb), rnti=c_rnti, n_id=n_id)
    dci, reason = None, "control message lost or C-RNTI CRC24C check failed"
    if not heard.lost and heard.payload is not None:
        try:
            dci, reason = unpack_dci_0_0(heard.payload, n_bwp_rb), None
        except ValueError as exc:
            reason = str(exc)
    return Dci1_0DecodeResult(
        dci=dci, valid=dci is not None, lost=dci is None, c_rnti=c_rnti, polar_result=heard, reason=reason
    )
