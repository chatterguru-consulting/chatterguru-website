"""Signal Journey SJ-3 (#2326): 3GPP TS 38.212 downlink control (PDCCH / DCI) polar code.

Implements the complete 5G NR downlink control polar coding chain (TS 38.212 sections 5.3.1,
5.4.1 and 7.3.2 to 7.3.4, plus TS 38.211 section 7.3.2.3 PDCCH scrambling):

- DCI CRC24C attachment with 24 leading ones and 16-bit RNTI masking (section 7.3.2), reusing
  ``compute_crc`` and ``CrcType.CRC24C`` from ``comms/nr_coding_chain.py``;
- distributed-CRC input bit interleaving and de-interleaving (section 5.3.1.1, Table 5.3.1.1-1);
- mother code length selection (section 5.3.1, ``n_min = 5``, ``n_max = 9``, ``N in 32..512``),
  reliability-sequence frozen/information bit selection (section 5.3.1.2, Table 5.3.1.2-1),
  and Kronecker polar transform ``G_N = F^(otimes n)``;
- rate matching (section 5.4.1): 32-sub-block interleaving (Table 5.4.1.1-1) with repetition,
  puncturing and shortening, plus its exact soft-LLR inverse;
- optional PDCCH scrambling/descrambling (TS 38.211 section 7.3.2.3) reusing ``scramble_bits``
  and ``descramble_llrs`` from ``comms/nr_coding_chain.py``;
- CRC-aided successive-cancellation list (CA-SCL) decoder (log-domain min-sum) that explicitly
  reports a lost or unverified control message (``lost=True, valid=False, payload=None``).

Table provenance (programmatically extracted — no value was typed from memory):

- Standard: 3GPP TS 38.212 V18.9.0 (2026-12), Release 18
  (``38212-i90.docx`` inside ``38212-i90.zip`` from
  ``https://www.3gpp.org/ftp/Specs/archive/38_series/38.212/``; the specification file itself
  is not committed to this repository).
- Independent entry-by-entry comparison: NVlabs/sionna
  (``src/sionna/phy/fec/polar/codes/polar_5G.csv``, ``encoding.py`` and ``utils.py`` at commit
  ``4470fba6d22629b9329416b96464eecf54f0bde6``, Apache-2.0 licence): 0 mismatches across
  Table 5.3.1.1-1 (164 entries), Table 5.3.1.2-1 (1,024 entries) and Table 5.4.1.1-1 (32 entries)
  (0 / 1,220 mismatches total). No external code was copied.

Not modelled here: uplink UCI polar coding (``n_max = 10``, parity-check polar bits ``n_PC > 0``,
channel interleaver ``I_BIL = 1``), CORESET / CCE-to-REG mapping, and blind search-space decoding
over multiple candidate DCI sizes.

Differs from comms/nr_ldpc: LDPC protects shared-channel data (PDSCH/PUSCH); this module
implements the polar code that protects downlink control information (PDCCH/DCI).

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): published-standard formulas with
fictional control messages and no conformance or real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math

import numpy as np

from sensor_scenario_studio.comms.nr_coding_chain import (
    MAX_C_INIT,
    MAX_RNTI,
    CrcType,
    compute_crc,
    descramble_llrs,
    scramble_bits,
)
from sensor_scenario_studio.comms.tr38901_tdl import (
    _frozen_array,
    _positive_int,
    _require,
)


TS38212_VERSION = "3GPP TS 38.212 V18.9.0 (2026-12), Release 18"
POLAR_TABLES_CANONICAL_SHA256 = "902128f62a884a2da81e941ebfcff11bcb9ee5ef2932aded4f94e0989fe5198b"

DCI_CRC_LENGTH = 24  # CRC24C (TS 38.212 section 7.3.2)
MAX_DCI_PAYLOAD_BITS = 140  # K = A + 24 <= K_IL^max = 164 (TS 38.212 section 7.3.1, 5.3.1.1)
K_IL_MAX = 164
DCI_N_MIN = 5  # N >= 32 (TS 38.212 section 5.3.1)
DCI_N_MAX = 9  # N <= 512 for downlink control (TS 38.212 section 7.3.3)
MAX_POLAR_OUTPUT_BITS = 8192  # E <= 8192 (TS 38.212 section 5.4.1)
MAX_PDCCH_SCRAMBLING_ID = 65535  # n_ID in {0, ..., 65535} (TS 38.211 section 7.3.2.3)
MAX_LIST_SIZE = 32
SHORTENED_ZERO_LLR = 1.0e4  # Known-zero LLR for shortened positions (TS 38.212 section 5.4.1.2)


# Table 5.3.1.1-1: Interleaving pattern Pi_IL^max (K_IL^max = 164).
PI_IL_MAX: tuple[int, ...] = (
    0, 2, 4, 7, 9, 14, 19, 20, 24, 25, 26, 28, 31, 34, 42, 45,
    49, 50, 51, 53, 54, 56, 58, 59, 61, 62, 65, 66, 67, 69, 70, 71,
    72, 76, 77, 81, 82, 83, 87, 88, 89, 91, 93, 95, 98, 101, 104, 106,
    108, 110, 111, 113, 115, 118, 119, 120, 122, 123, 126, 127, 129, 132, 134, 138,
    139, 140, 1, 3, 5, 8, 10, 15, 21, 27, 29, 32, 35, 43, 46, 52,
    55, 57, 60, 63, 68, 73, 78, 84, 90, 92, 94, 96, 99, 102, 105, 107,
    109, 112, 114, 116, 121, 124, 128, 130, 133, 135, 141, 6, 11, 16, 22, 30,
    33, 36, 44, 47, 64, 74, 79, 85, 97, 100, 103, 117, 125, 131, 136, 142,
    12, 17, 23, 37, 48, 75, 80, 86, 137, 143, 13, 18, 38, 144, 39, 145,
    40, 146, 41, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156, 157, 158, 159,
    160, 161, 162, 163,
)

# Table 5.3.1.2-1: Polar sequence Q_0^(N_max-1) (N_max = 1024), ascending reliability order.
POLAR_RELIABILITY_SEQUENCE: tuple[int, ...] = (
    0, 1, 2, 4, 8, 16, 32, 3, 5, 64, 9, 6, 17, 10, 18, 128,
    12, 33, 65, 20, 256, 34, 24, 36, 7, 129, 66, 512, 11, 40, 68, 130,
    19, 13, 48, 14, 72, 257, 21, 132, 35, 258, 26, 513, 80, 37, 25, 22,
    136, 260, 264, 38, 514, 96, 67, 41, 144, 28, 69, 42, 516, 49, 74, 272,
    160, 520, 288, 528, 192, 544, 70, 44, 131, 81, 50, 73, 15, 320, 133, 52,
    23, 134, 384, 76, 137, 82, 56, 27, 97, 39, 259, 84, 138, 145, 261, 29,
    43, 98, 515, 88, 140, 30, 146, 71, 262, 265, 161, 576, 45, 100, 640, 51,
    148, 46, 75, 266, 273, 517, 104, 162, 53, 193, 152, 77, 164, 768, 268, 274,
    518, 54, 83, 57, 521, 112, 135, 78, 289, 194, 85, 276, 522, 58, 168, 139,
    99, 86, 60, 280, 89, 290, 529, 524, 196, 141, 101, 147, 176, 142, 530, 321,
    31, 200, 90, 545, 292, 322, 532, 263, 149, 102, 105, 304, 296, 163, 92, 47,
    267, 385, 546, 324, 208, 386, 150, 153, 165, 106, 55, 328, 536, 577, 548, 113,
    154, 79, 269, 108, 578, 224, 166, 519, 552, 195, 270, 641, 523, 275, 580, 291,
    59, 169, 560, 114, 277, 156, 87, 197, 116, 170, 61, 531, 525, 642, 281, 278,
    526, 177, 293, 388, 91, 584, 769, 198, 172, 120, 201, 336, 62, 282, 143, 103,
    178, 294, 93, 644, 202, 592, 323, 392, 297, 770, 107, 180, 151, 209, 284, 648,
    94, 204, 298, 400, 608, 352, 325, 533, 155, 210, 305, 547, 300, 109, 184, 534,
    537, 115, 167, 225, 326, 306, 772, 157, 656, 329, 110, 117, 212, 171, 776, 330,
    226, 549, 538, 387, 308, 216, 416, 271, 279, 158, 337, 550, 672, 118, 332, 579,
    540, 389, 173, 121, 553, 199, 784, 179, 228, 338, 312, 704, 390, 174, 554, 581,
    393, 283, 122, 448, 353, 561, 203, 63, 340, 394, 527, 582, 556, 181, 295, 285,
    232, 124, 205, 182, 643, 562, 286, 585, 299, 354, 211, 401, 185, 396, 344, 586,
    645, 593, 535, 240, 206, 95, 327, 564, 800, 402, 356, 307, 301, 417, 213, 568,
    832, 588, 186, 646, 404, 227, 896, 594, 418, 302, 649, 771, 360, 539, 111, 331,
    214, 309, 188, 449, 217, 408, 609, 596, 551, 650, 229, 159, 420, 310, 541, 773,
    610, 657, 333, 119, 600, 339, 218, 368, 652, 230, 391, 313, 450, 542, 334, 233,
    555, 774, 175, 123, 658, 612, 341, 777, 220, 314, 424, 395, 673, 583, 355, 287,
    183, 234, 125, 557, 660, 616, 342, 316, 241, 778, 563, 345, 452, 397, 403, 207,
    674, 558, 785, 432, 357, 187, 236, 664, 624, 587, 780, 705, 126, 242, 565, 398,
    346, 456, 358, 405, 303, 569, 244, 595, 189, 566, 676, 361, 706, 589, 215, 786,
    647, 348, 419, 406, 464, 680, 801, 362, 590, 409, 570, 788, 597, 572, 219, 311,
    708, 598, 601, 651, 421, 792, 802, 611, 602, 410, 231, 688, 653, 248, 369, 190,
    364, 654, 659, 335, 480, 315, 221, 370, 613, 422, 425, 451, 614, 543, 235, 412,
    343, 372, 775, 317, 222, 426, 453, 237, 559, 833, 804, 712, 834, 661, 808, 779,
    617, 604, 433, 720, 816, 836, 347, 897, 243, 662, 454, 318, 675, 618, 898, 781,
    376, 428, 665, 736, 567, 840, 625, 238, 359, 457, 399, 787, 591, 678, 434, 677,
    349, 245, 458, 666, 620, 363, 127, 191, 782, 407, 436, 626, 571, 465, 681, 246,
    707, 350, 599, 668, 790, 460, 249, 682, 573, 411, 803, 789, 709, 365, 440, 628,
    689, 374, 423, 466, 793, 250, 371, 481, 574, 413, 603, 366, 468, 655, 900, 805,
    615, 684, 710, 429, 794, 252, 373, 605, 848, 690, 713, 632, 482, 806, 427, 904,
    414, 223, 663, 692, 835, 619, 472, 455, 796, 809, 714, 721, 837, 716, 864, 810,
    606, 912, 722, 696, 377, 435, 817, 319, 621, 812, 484, 430, 838, 667, 488, 239,
    378, 459, 622, 627, 437, 380, 818, 461, 496, 669, 679, 724, 841, 629, 351, 467,
    438, 737, 251, 462, 442, 441, 469, 247, 683, 842, 738, 899, 670, 783, 849, 820,
    728, 928, 791, 367, 901, 630, 685, 844, 633, 711, 253, 691, 824, 902, 686, 740,
    850, 375, 444, 470, 483, 415, 485, 905, 795, 473, 634, 744, 852, 960, 865, 693,
    797, 906, 715, 807, 474, 636, 694, 254, 717, 575, 913, 798, 811, 379, 697, 431,
    607, 489, 866, 723, 486, 908, 718, 813, 476, 856, 839, 725, 698, 914, 752, 868,
    819, 814, 439, 929, 490, 623, 671, 739, 916, 463, 843, 381, 497, 930, 821, 726,
    961, 872, 492, 631, 729, 700, 443, 741, 845, 920, 382, 822, 851, 730, 498, 880,
    742, 445, 471, 635, 932, 687, 903, 825, 500, 846, 745, 826, 732, 446, 962, 936,
    475, 853, 867, 637, 907, 487, 695, 746, 828, 753, 854, 857, 504, 799, 255, 964,
    909, 719, 477, 915, 638, 748, 944, 869, 491, 699, 754, 858, 478, 968, 383, 910,
    815, 976, 870, 917, 727, 493, 873, 701, 931, 756, 860, 499, 731, 823, 922, 874,
    918, 502, 933, 743, 760, 881, 494, 702, 921, 501, 876, 847, 992, 447, 733, 827,
    934, 882, 937, 963, 747, 505, 855, 924, 734, 829, 965, 938, 884, 506, 749, 945,
    966, 755, 859, 940, 830, 911, 871, 639, 888, 479, 946, 750, 969, 508, 861, 757,
    970, 919, 875, 862, 758, 948, 977, 923, 972, 761, 877, 952, 495, 703, 935, 978,
    883, 762, 503, 925, 878, 735, 993, 885, 939, 994, 980, 926, 764, 941, 967, 886,
    831, 947, 507, 889, 984, 751, 942, 996, 971, 890, 509, 949, 973, 1000, 892, 950,
    863, 759, 1008, 510, 979, 953, 763, 974, 954, 879, 981, 982, 927, 995, 765, 956,
    887, 985, 997, 986, 943, 891, 998, 766, 511, 988, 1001, 951, 1002, 893, 975, 894,
    1009, 955, 1004, 1010, 957, 983, 958, 987, 1012, 999, 1016, 767, 989, 1003, 990, 1005,
    959, 1011, 1013, 895, 1006, 1014, 1017, 1018, 991, 1020, 1007, 1015, 1019, 1021, 1022, 1023,
)

# Table 5.4.1.1-1: Sub-block interleaver pattern P(i) for i = 0..31.
SUBBLOCK_INTERLEAVER_PATTERN: tuple[int, ...] = (
    0, 1, 2, 4, 3, 5, 6, 7, 8, 16, 9, 17, 10, 18, 11, 19,
    12, 20, 13, 21, 14, 22, 15, 23, 24, 25, 26, 28, 27, 29, 30, 31,
)


# -------------------------------------------------------------------------------------- input helpers


def _as_bits(bits, name: str, *, min_len: int = 1, max_len: int = MAX_POLAR_OUTPUT_BITS) -> np.ndarray:
    arr = np.asarray(bits)
    _require(arr.ndim == 1, f"{name} must be a 1-D bit vector")
    _require(min_len <= arr.size <= max_len, f"{name} length {arr.size} must be in [{min_len}, {max_len}]")
    if arr.dtype == np.bool_:
        return arr.astype(np.uint8, copy=True)
    _require(np.issubdtype(arr.dtype, np.integer), f"{name} must contain integer or boolean bits (0 or 1)")
    _require(bool(np.all((arr == 0) | (arr == 1))), f"{name} must contain only 0 and 1 values")
    return np.ascontiguousarray(arr, dtype=np.uint8)


def _as_llrs(llrs, name: str, *, expected_len: int | None = None) -> np.ndarray:
    arr = np.asarray(llrs)
    _require(arr.ndim == 1 and arr.size > 0, f"{name} must be a non-empty 1-D vector")
    _require(arr.size <= MAX_POLAR_OUTPUT_BITS, f"{name} length {arr.size} exceeds {MAX_POLAR_OUTPUT_BITS}")
    if expected_len is not None:
        _require(arr.size == expected_len, f"{name} must have length {expected_len}, got {arr.size}")
    _require(
        np.issubdtype(arr.dtype, np.integer) or np.issubdtype(arr.dtype, np.floating),
        f"{name} must contain finite real LLRs",
    )
    out = np.ascontiguousarray(arr, dtype=np.float64)
    _require(bool(np.all(np.isfinite(out))), f"{name} must contain only finite values")
    return out


def _rnti_bits(rnti: int) -> np.ndarray:
    val = _positive_int(rnti, "rnti", 0)
    _require(val <= MAX_RNTI, f"rnti must be in [0, {MAX_RNTI}], got {val}")
    return np.fromiter(((val >> (15 - i)) & 1 for i in range(16)), dtype=np.uint8, count=16)


# ------------------------------------------------------------------ 1. DCI CRC24C + RNTI (TS 38.212 7.3.2)


@dataclass(frozen=True)
class DciCrcResult:
    """Result of DCI CRC24C + RNTI verification (inverse of ``attach_dci_crc``)."""

    payload: np.ndarray
    valid: bool
    rnti: int


def attach_dci_crc(payload_bits, rnti: int = 0) -> np.ndarray:
    """Attach CRC24C with 24 leading ones and 16-bit RNTI masking (TS 38.212 section 7.3.2).

    Reuses ``compute_crc(..., CrcType.CRC24C)`` from ``comms/nr_coding_chain.py``. The 24
    prepended ones ensure an all-zero DCI payload has a non-zero CRC so a missing control
    message cannot pass blind detection as all zeros.
    """
    payload = _as_bits(payload_bits, "payload_bits", min_len=1, max_len=MAX_DCI_PAYLOAD_BITS)
    mask = _rnti_bits(rnti)
    prefixed = np.concatenate((np.ones(DCI_CRC_LENGTH, dtype=np.uint8), payload))
    parity = compute_crc(prefixed, CrcType.CRC24C).copy()
    parity[8:] ^= mask
    return _frozen_array(np.concatenate((payload, parity)), np.uint8)


def check_dci_crc(bits, rnti: int = 0) -> DciCrcResult:
    """Unmask the trailing 16 bits with ``rnti`` and verify CRC24C with 24 leading ones."""
    vec = _as_bits(bits, "bits", min_len=DCI_CRC_LENGTH + 1, max_len=K_IL_MAX)
    mask = _rnti_bits(rnti)
    payload = vec[:-DCI_CRC_LENGTH]
    received_crc = vec[-DCI_CRC_LENGTH:].copy()
    received_crc[8:] ^= mask
    prefixed = np.concatenate((np.ones(DCI_CRC_LENGTH, dtype=np.uint8), payload))
    computed_crc = compute_crc(prefixed, CrcType.CRC24C)
    return DciCrcResult(
        payload=_frozen_array(payload, np.uint8),
        valid=bool(np.array_equal(computed_crc, received_crc)),
        rnti=int(rnti),
    )


# -------------------------------------------------------------- 2. Input bit interleaver (TS 38.212 5.3.1.1)


@lru_cache(maxsize=256)
def dci_interleaver_pattern(k_bits: int) -> np.ndarray:
    """Return Pi(0..K-1) from Table 5.3.1.1-1 for ``1 <= K <= 164`` (TS 38.212 section 5.3.1.1)."""
    k = _positive_int(k_bits, "k_bits", 1)
    _require(k <= K_IL_MAX, f"k_bits must be at most {K_IL_MAX}, got {k}")
    offset = K_IL_MAX - k
    pi = np.array([v - offset for v in PI_IL_MAX if v >= offset], dtype=np.int64)
    return _frozen_array(pi, np.int64)


def interleave_dci_bits(bits) -> np.ndarray:
    """Distributed-CRC input bit interleaver c'(k) = c(Pi(k)) (TS 38.212 section 5.3.1.1)."""
    vec = _as_bits(bits, "bits", min_len=1, max_len=K_IL_MAX)
    pi = dci_interleaver_pattern(int(vec.size))
    return _frozen_array(vec[pi], np.uint8)


def deinterleave_dci_bits(bits) -> np.ndarray:
    """Exact inverse of ``interleave_dci_bits``: c(Pi(k)) = c'(k)."""
    vec = _as_bits(bits, "bits", min_len=1, max_len=K_IL_MAX)
    pi = dci_interleaver_pattern(int(vec.size))
    out = np.empty_like(vec)
    out[pi] = vec
    return _frozen_array(out, np.uint8)


# ------------------------------------------- 3. Mother length, frozen set & sub-block pattern (5.3.1, 5.4.1.1)


def polar_mother_length(
    k_bits: int,
    output_bits: int,
    *,
    n_max: int = DCI_N_MAX,
    n_min: int = DCI_N_MIN,
) -> int:
    """Polar mother code length N = 2^n (TS 38.212 section 5.3.1, default DCI n_max = 9)."""
    k = _positive_int(k_bits, "k_bits", 1)
    e = _positive_int(output_bits, "output_bits", 1)
    n_hi = _positive_int(n_max, "n_max", 5)
    n_lo = _positive_int(n_min, "n_min", 5)
    _require(n_lo <= n_hi <= 10, f"n_min/n_max must satisfy 5 <= n_min <= n_max <= 10, got {n_lo}, {n_hi}")
    _require(e <= MAX_POLAR_OUTPUT_BITS, f"output_bits must be at most {MAX_POLAR_OUTPUT_BITS}, got {e}")
    _require(e >= k, f"output_bits ({e}) must be at least k_bits ({k})")

    ceil_log2_e = (e - 1).bit_length()
    if (8 * e <= 9 * (1 << max(ceil_log2_e - 1, 0))) and (16 * k < 9 * e):
        n1 = ceil_log2_e - 1
    else:
        n1 = ceil_log2_e
    n2 = math.ceil(math.log2(8 * k))
    n = max(min(n1, n2, n_hi), n_lo)
    mother = 1 << n
    _require(k <= mother, f"k_bits ({k}) exceeds polar mother length N ({mother})")
    return mother


@lru_cache(maxsize=16)
def subblock_interleaver_indices(n_mother: int) -> np.ndarray:
    """Return J(0..N-1) from Table 5.4.1.1-1 for power-of-two ``N >= 32`` (TS 38.212 section 5.4.1.1)."""
    n = _positive_int(n_mother, "n_mother", 32)
    _require((n & (n - 1)) == 0 and n <= 1024, f"n_mother must be a power of 2 in [32, 1024], got {n}")
    block_size = n // 32
    idx = np.arange(n, dtype=np.int64)
    p_arr = np.array(SUBBLOCK_INTERLEAVER_PATTERN, dtype=np.int64)
    j_map = p_arr[idx // block_size] * block_size + (idx % block_size)
    return _frozen_array(j_map, np.int64)


@dataclass(frozen=True)
class PolarCodeSpec:
    """Frozen/information bit layout and rate-matching mode for one DCI polar code block."""

    k_bits: int
    output_bits: int
    mother_length: int
    rate_match_mode: str  # "repetition", "puncturing", or "shortening"
    info_indices: np.ndarray  # ascending bit indices in [0, N)
    frozen_mask: np.ndarray  # bool array of length N (True = frozen to 0)
    subblock_indices: np.ndarray  # J(0..N-1)


@lru_cache(maxsize=256)
def build_dci_polar_spec(k_bits: int, output_bits: int) -> PolarCodeSpec:
    """Construct the TS 38.212 section 5.3.1.2 / 5.4.1.1 polar code specification for DCI (I_IL=1, n_max=9)."""
    k = _positive_int(k_bits, "k_bits", DCI_CRC_LENGTH + 1)
    _require(k <= K_IL_MAX, f"DCI k_bits must be in [{DCI_CRC_LENGTH + 1}, {K_IL_MAX}], got {k}")
    e = _positive_int(output_bits, "output_bits", k)
    _require(e <= MAX_POLAR_OUTPUT_BITS, f"output_bits must be at most {MAX_POLAR_OUTPUT_BITS}, got {e}")

    n = polar_mother_length(k, e, n_max=DCI_N_MAX, n_min=DCI_N_MIN)
    j_map = subblock_interleaver_indices(n)

    # Pre-frozen set Q_F_tmp^N per TS 38.212 section 5.4.1.1.
    pre_frozen: set[int] = set()
    if e >= n:
        mode = "repetition"
    elif 16 * k <= 7 * e:
        mode = "puncturing"
        for idx in range(n - e):
            pre_frozen.add(int(j_map[idx]))
        if 4 * e >= 3 * n:
            extra_end = math.ceil((3 * n) / 4.0 - e / 2.0)
        else:
            extra_end = math.ceil((9 * n) / 16.0 - e / 4.0)
        for idx in range(max(0, extra_end)):
            pre_frozen.add(idx)
    else:
        mode = "shortening"
        for idx in range(e, n):
            pre_frozen.add(int(j_map[idx]))

    # Reliability sequence Q_0^(N-1) restricted to indices < N, excluding pre-frozen bits.
    available = [idx for idx in POLAR_RELIABILITY_SEQUENCE if idx < n and idx not in pre_frozen]
    _require(
        len(available) >= k,
        f"only {len(available)} non-frozen positions available for k_bits={k} (N={n}, E={e})",
    )
    info_indices = np.sort(np.array(available[-k:], dtype=np.int64))
    frozen_mask = np.ones(n, dtype=bool)
    frozen_mask[info_indices] = False

    return PolarCodeSpec(
        k_bits=k,
        output_bits=e,
        mother_length=n,
        rate_match_mode=mode,
        info_indices=_frozen_array(info_indices, np.int64),
        frozen_mask=_frozen_array(frozen_mask, bool),
        subblock_indices=j_map,
    )


# ----------------------------------------------------------- 4. Polar transform & rate matching (5.3.1.2, 5.4.1.2)


def polar_transform(u_bits) -> np.ndarray:
    """Compute d = u * F^(otimes n) mod 2 where F = [[1, 0], [1, 1]] (TS 38.212 section 5.3.1.2)."""
    vec = _as_bits(u_bits, "u_bits", min_len=2, max_len=1024)
    n = int(vec.size)
    _require((n & (n - 1)) == 0, f"u_bits length must be a power of 2, got {n}")
    out = vec.copy()
    step = 1
    while step < n:
        view = out.reshape(-1, 2 * step)
        view[:, :step] ^= view[:, step:]
        step <<= 1
    return _frozen_array(out, np.uint8)


def polar_encode_core(interleaved_bits, spec: PolarCodeSpec) -> np.ndarray:
    """Place ``K`` interleaved bits into ``Q_I^N`` (frozen bits = 0) and apply the polar transform."""
    _require(isinstance(spec, PolarCodeSpec), "spec must be a PolarCodeSpec")
    vec = _as_bits(interleaved_bits, "interleaved_bits", min_len=spec.k_bits, max_len=spec.k_bits)
    u = np.zeros(spec.mother_length, dtype=np.uint8)
    u[spec.info_indices] = vec
    return polar_transform(u)


def polar_rate_match(coded_bits, spec: PolarCodeSpec) -> np.ndarray:
    """Sub-block interleave and select ``E`` bits (repetition, puncturing or shortening; TS 38.212 5.4.1)."""
    _require(isinstance(spec, PolarCodeSpec), "spec must be a PolarCodeSpec")
    d = _as_bits(coded_bits, "coded_bits", min_len=spec.mother_length, max_len=spec.mother_length)
    y = d[spec.subblock_indices]
    n = spec.mother_length
    e = spec.output_bits
    if spec.rate_match_mode == "repetition":
        out = y[np.arange(e) % n]
    elif spec.rate_match_mode == "puncturing":
        out = y[n - e :]
    else:
        out = y[:e]
    return _frozen_array(out, np.uint8)


def polar_derate_match_llrs(llrs, spec: PolarCodeSpec) -> np.ndarray:
    """Soft-LLR inverse of ``polar_rate_match`` (positive LLR favours 0).

    - repetition: sums LLRs of repeated occurrences;
    - puncturing: sets punctured positions to ``0.0`` (unknown);
    - shortening: sets shortened positions to ``+SHORTENED_ZERO_LLR`` (known zero);
    then undoes the 32-sub-block interleaver.
    """
    _require(isinstance(spec, PolarCodeSpec), "spec must be a PolarCodeSpec")
    e_llrs = _as_llrs(llrs, "llrs", expected_len=spec.output_bits)
    n = spec.mother_length
    e = spec.output_bits
    if spec.rate_match_mode == "repetition":
        y_llrs = np.bincount(np.arange(e) % n, weights=e_llrs, minlength=n).astype(np.float64)
    elif spec.rate_match_mode == "puncturing":
        y_llrs = np.zeros(n, dtype=np.float64)
        y_llrs[n - e :] = e_llrs
    else:
        y_llrs = np.full(n, SHORTENED_ZERO_LLR, dtype=np.float64)
        y_llrs[:e] = e_llrs

    d_llrs = np.empty(n, dtype=np.float64)
    d_llrs[spec.subblock_indices] = y_llrs
    return _frozen_array(d_llrs, np.float64)


# ----------------------------------------------------------- 5. PDCCH scrambling (TS 38.211 7.3.2.3)


def pdcch_scrambling_init(n_id: int, rnti: int = 0) -> int:
    """PDCCH scrambling seed c_init = (n_RNTI * 2^16 + n_ID) mod 2^31 (TS 38.211 section 7.3.2.3)."""
    scram_id = _positive_int(n_id, "n_id", 0)
    _require(scram_id <= MAX_PDCCH_SCRAMBLING_ID, f"n_id must be in [0, {MAX_PDCCH_SCRAMBLING_ID}], got {scram_id}")
    n_rnti = _positive_int(rnti, "rnti", 0)
    _require(n_rnti <= MAX_RNTI, f"rnti must be in [0, {MAX_RNTI}], got {n_rnti}")
    return ((n_rnti << 16) + scram_id) & MAX_C_INIT


def scramble_pdcch_bits(bits, n_id: int, rnti: int = 0) -> np.ndarray:
    """Scramble rate-matched PDCCH bits using ``nr_coding_chain.scramble_bits``."""
    return scramble_bits(bits, pdcch_scrambling_init(n_id, rnti))


def descramble_pdcch_llrs(llrs, n_id: int, rnti: int = 0) -> np.ndarray:
    """Descramble PDCCH soft LLRs using ``nr_coding_chain.descramble_llrs``."""
    return descramble_llrs(llrs, pdcch_scrambling_init(n_id, rnti))


# ----------------------------------------------------------- 6. CA-SCL decoder & end-to-end PDCCH DCI


def _f_minsum(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Hardware-friendly log-domain check-node LLR update: sign(a) * sign(b) * min(|a|, |b|)."""
    sign = np.where((a < 0.0) ^ (b < 0.0), -1.0, 1.0)
    return sign * np.minimum(np.abs(a), np.abs(b))


def polar_scl_decode(
    d_llrs,
    spec: PolarCodeSpec,
    *,
    list_size: int = 8,
) -> tuple[np.ndarray, np.ndarray]:
    """Log-domain successive-cancellation list (SCL) decoder.

    Returns ``(candidates_info_bits, path_metrics)`` sorted by ascending path metric (best first),
    where ``candidates_info_bits`` has shape ``(M, spec.k_bits)`` (``1 <= M <= list_size``) and
    holds the interleaved information+CRC bits in ``Q_I^N`` order.
    """
    _require(isinstance(spec, PolarCodeSpec), "spec must be a PolarCodeSpec")
    l_max = _positive_int(list_size, "list_size", 1)
    _require(l_max <= MAX_LIST_SIZE, f"list_size must be in [1, {MAX_LIST_SIZE}], got {l_max}")
    root_llr = _as_llrs(d_llrs, "d_llrs", expected_len=spec.mother_length)
    n = spec.mother_length
    frozen = spec.frozen_mask

    def step(
        alpha: np.ndarray,
        start: int,
        pm: np.ndarray,
        u_paths: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        l_cur, width = alpha.shape
        if width == 1:
            llr = alpha[:, 0]
            if frozen[start]:
                new_pm = pm + np.where(llr < 0.0, -llr, 0.0)
                u_paths[:, start] = 0
                beta = np.zeros((l_cur, 1), dtype=np.uint8)
                return new_pm, u_paths, beta, np.arange(l_cur, dtype=np.int64)

            pm0 = pm + np.where(llr < 0.0, -llr, 0.0)
            pm1 = pm + np.where(llr > 0.0, llr, 0.0)
            cand_pm = np.concatenate((pm0, pm1))
            cand_parent = np.concatenate((np.arange(l_cur, dtype=np.int64), np.arange(l_cur, dtype=np.int64)))
            cand_bit = np.concatenate((np.zeros(l_cur, dtype=np.uint8), np.ones(l_cur, dtype=np.uint8)))
            order = np.argsort(cand_pm, kind="mergesort")[:l_max]
            sel_parent = cand_parent[order]
            sel_bit = cand_bit[order]
            new_u = u_paths[sel_parent].copy()
            new_u[:, start] = sel_bit
            return cand_pm[order], new_u, sel_bit[:, None], sel_parent

        half = width // 2
        alpha_l = _f_minsum(alpha[:, :half], alpha[:, half:])
        pm, u_paths, beta_l, map_l = step(alpha_l, start, pm, u_paths)
        alpha_aligned = alpha[map_l]

        alpha_r = np.where(beta_l == 1, -alpha_aligned[:, :half], alpha_aligned[:, :half]) + alpha_aligned[:, half:]
        pm, u_paths, beta_r, map_r = step(alpha_r, start + half, pm, u_paths)
        beta_l_aligned = beta_l[map_r]
        total_map = map_l[map_r]
        beta = np.concatenate((beta_l_aligned ^ beta_r, beta_r), axis=1)
        return pm, u_paths, beta, total_map

    init_alpha = root_llr[None, :]
    init_pm = np.zeros(1, dtype=np.float64)
    init_u = np.zeros((1, n), dtype=np.uint8)
    final_pm, final_u, _, _ = step(init_alpha, 0, init_pm, init_u)
    candidates = final_u[:, spec.info_indices]
    return _frozen_array(candidates, np.uint8), _frozen_array(final_pm, np.float64)


@dataclass(frozen=True)
class PolarDciDecodeResult:
    """Receiver-side PDCCH DCI decoding result (CA-SCL + CRC24C + RNTI verification).

    When no path in the SCL list passes the CRC24C + RNTI check — or when the control channel
    was withheld / zero-energy — ``valid`` is ``False``, ``lost`` is ``True`` and ``payload`` is
    ``None`` so downstream data decoding knows the scheduling grant was lost.
    """

    payload: np.ndarray | None
    valid: bool
    lost: bool
    rnti: int
    list_size: int
    selected_rank: int | None
    path_metric: float | None
    spec: PolarCodeSpec


def encode_pdcch_dci(
    payload_bits,
    output_bits: int,
    *,
    rnti: int = 0,
    n_id: int | None = None,
    scramble_rnti: int = 0,
) -> tuple[np.ndarray, PolarCodeSpec]:
    """Encode a downlink control message (DCI) through TS 38.212 sections 7.3.2 to 7.3.4.

    Steps: CRC24C with 24 leading ones + RNTI mask -> distributed-CRC interleaver (Table 5.3.1.1-1)
    -> polar encode (Table 5.3.1.2-1) -> rate match (Table 5.4.1.1-1) -> optional PDCCH scrambling
    (TS 38.211 section 7.3.2.3) when ``n_id`` is given.
    """
    with_crc = attach_dci_crc(payload_bits, rnti=rnti)
    spec = build_dci_polar_spec(int(with_crc.size), output_bits)
    interleaved = interleave_dci_bits(with_crc)
    coded = polar_encode_core(interleaved, spec)
    matched = polar_rate_match(coded, spec)
    if n_id is not None:
        matched = scramble_pdcch_bits(matched, n_id=n_id, rnti=scramble_rnti)
    return matched, spec


def decode_pdcch_dci(
    llrs,
    payload_length: int,
    *,
    rnti: int = 0,
    list_size: int = 8,
    n_id: int | None = None,
    scramble_rnti: int = 0,
) -> PolarDciDecodeResult:
    """Decode a downlink control message (DCI) with CRC-aided SCL and report lost messages cleanly.

    Passing ``llrs=None`` (withheld control channel) or an all-zero LLR vector returns
    ``valid=False, lost=True, payload=None``.
    """
    a_len = _positive_int(payload_length, "payload_length", 1)
    _require(a_len <= MAX_DCI_PAYLOAD_BITS, f"payload_length must be in [1, {MAX_DCI_PAYLOAD_BITS}], got {a_len}")
    _rnti_bits(rnti)
    l_max = _positive_int(list_size, "list_size", 1)
    _require(l_max <= MAX_LIST_SIZE, f"list_size must be in [1, {MAX_LIST_SIZE}], got {l_max}")
    k_bits = a_len + DCI_CRC_LENGTH

    if llrs is None:
        # Withheld control channel: construct minimal valid spec for reporting and return lost=True.
        fallback_spec = build_dci_polar_spec(k_bits, max(108, k_bits))
        return PolarDciDecodeResult(
            payload=None,
            valid=False,
            lost=True,
            rnti=int(rnti),
            list_size=l_max,
            selected_rank=None,
            path_metric=None,
            spec=fallback_spec,
        )

    rx_llrs = _as_llrs(llrs, "llrs")
    spec = build_dci_polar_spec(k_bits, int(rx_llrs.size))
    if not bool(np.any(rx_llrs != 0.0)):
        return PolarDciDecodeResult(
            payload=None,
            valid=False,
            lost=True,
            rnti=int(rnti),
            list_size=l_max,
            selected_rank=None,
            path_metric=None,
            spec=spec,
        )

    if n_id is not None:
        rx_llrs = descramble_pdcch_llrs(rx_llrs, n_id=n_id, rnti=scramble_rnti)
    d_llrs = polar_derate_match_llrs(rx_llrs, spec)
    candidates, path_metrics = polar_scl_decode(d_llrs, spec, list_size=l_max)

    for rank in range(candidates.shape[0]):
        uninterleaved = deinterleave_dci_bits(candidates[rank])
        crc_res = check_dci_crc(uninterleaved, rnti=rnti)
        if crc_res.valid:
            return PolarDciDecodeResult(
                payload=crc_res.payload,
                valid=True,
                lost=False,
                rnti=int(rnti),
                list_size=l_max,
                selected_rank=rank,
                path_metric=float(path_metrics[rank]),
                spec=spec,
            )

    return PolarDciDecodeResult(
        payload=None,
        valid=False,
        lost=True,
        rnti=int(rnti),
        list_size=l_max,
        selected_rank=None,
        path_metric=float(path_metrics[0]) if path_metrics.size else None,
        spec=spec,
    )
