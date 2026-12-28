"""Signal Journey SJ-4 (#2326): 3GPP PUCCH format 0 carrying one HARQ-ACK bit (the phone's answer).

Implements single-bit HARQ-ACK generation and three-state detection (``received``, ``send_again``,
or ``nothing_heard``) directly from the published 3GPP specifications:

- **3GPP TS 38.211 V20.0.0 (2026-12)**:
  - Clause 5.2.2 and 5.2.2.2 (Table 5.2.2.2-2): length-12 low-PAPR base sequences
    ``r_bar_(u,0)(n) = exp(j * phi(n) * pi / 4)`` for groups ``u = 0..29`` and ``n = 0..11``;
  - Clause 6.3.2.2.2 and 6.3.2.3: PUCCH format 0 cyclic shift
    ``alpha_l = (2 * pi / 12) * ((m_0 + m_cs + n_cs) mod 12)`` and sequence generation
    ``r_(u,0)^(alpha, 0)(n) = exp(j * alpha * n) * r_bar_(u,0)(n)`` over 1 or 2 OFDM symbols,
    with optional cyclic-shift hopping ``n_cs(n_s,f^mu, l)`` reusing ``nr_coding_chain.gold_sequence``.
- **3GPP TS 38.213 V20.0.0 (2026-12)**:
  - Clause 9.2.3 (Table 9.2.3-3): mapping of one HARQ-ACK bit to PUCCH format 0 cyclic shift
    offset: ``0`` (NACK / send again) -> ``m_cs = 0``, ``1`` (ACK / received) -> ``m_cs = 6``.

Table provenance (extracted programmatically — no value was typed from memory):
- Extracted from official ``3GPP TS 38.211 V20.0.0 (2026-12)`` (``38211-k00.docx``, not committed).
- Checked entry-by-entry against ``srsran/srsRAN_Project`` at commit
  ``4bf1543936d062686d64c10724d2f27a9854f065`` (``low_papr_sequence_generator_impl.cpp``,
  AGPL-3.0-only, read-only table verification; no external code was copied): **0 / 360 mismatches**.

What is left out of this module:
- scheduling requests (SR) and combined HARQ-ACK + SR cyclic-shift offsets;
- two-bit HARQ-ACK answers (Table 9.2.3-4);
- multiplexing several phones on the same PRB (different ``m_0`` / orthogonal cover codes);
- intra-slot and inter-slot frequency hopping (and interlaced mapping ``m_int``);
- PUCCH formats 1, 2, 3 and 4.

Differs from ``comms/nr_dci`` and ``comms/nr_polar``: those modules carry downlink scheduling grants
(PDCCH / DCI); this module carries the phone's 1-bit uplink HARQ-ACK reply on PUCCH format 0.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): published-standard sequences with
fictional uplink replies and no conformance or real-network performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math

import numpy as np

from sensor_scenario_studio.comms.nr_coding_chain import gold_sequence
from sensor_scenario_studio.comms.nr_ofdm_phy import SUBCARRIERS_PER_RB, SYMBOLS_PER_SLOT
from sensor_scenario_studio.comms.tr38901_tdl import _frozen_array, _positive_int, _real_scalar, _require


TS_38_211_VERSION = "3GPP TS 38.211 V20.0.0 (2026-12), Clauses 5.2.2 and 6.3.2.3"
TS_38_213_VERSION = "3GPP TS 38.213 V20.0.0 (2026-12), Clause 9.2.3 (Table 9.2.3-3)"

PUCCH_SEQUENCE_LENGTH = SUBCARRIERS_PER_RB  # 12 subcarriers (1 PRB)
NUM_SEQUENCE_GROUPS = 30  # u = 0..29 (TS 38.211 Table 5.2.2.2-2)
MAX_HOPPING_ID = 1023  # n_ID in [0, 1023] (TS 38.211 6.3.2.2.2)

# TS 38.213 Table 9.2.3-3: 1-bit HARQ-ACK -> cyclic shift offset m_cs.
HARQ_ACK_NACK_MCS = 0  # HARQ-ACK value 0 (send again / NACK)
HARQ_ACK_ACK_MCS = 6  # HARQ-ACK value 1 (received / ACK)

DEFAULT_FALSE_ALARM_TARGET = 0.01  # 1% DTX false-alarm target (cf. TS 38.104 8.3.2)

# TS 38.211 V20.0.0 Table 5.2.2.2-2: phi(0..11) for M_ZC = 12, u = 0..29 (programmatically extracted).
PUCCH_PHI_12: tuple[tuple[int, ...], ...] = (
    (-3,  1, -3, -3, -3,  3, -3, -1,  1,  1,  1, -3),  # u =  0
    (-3,  3,  1, -3,  1,  3, -1, -1,  1,  3,  3,  3),  # u =  1
    (-3,  3,  3,  1, -3,  3, -1,  1,  3, -3,  3, -3),  # u =  2
    (-3, -3, -1,  3,  3,  3, -3,  3, -3,  1, -1, -3),  # u =  3
    (-3, -1, -1,  1,  3,  1,  1, -1,  1, -1, -3,  1),  # u =  4
    (-3, -3,  3,  1, -3, -3, -3, -1,  3, -1,  1,  3),  # u =  5
    ( 1, -1,  3, -1, -1, -1, -3, -1,  1,  1,  1, -3),  # u =  6
    (-1, -3,  3, -1, -3, -3, -3, -1,  1, -1,  1, -3),  # u =  7
    (-3, -1,  3,  1, -3, -1, -3,  3,  1,  3,  3,  1),  # u =  8
    (-3, -1, -1, -3, -3, -1, -3,  3,  1,  3, -1, -3),  # u =  9
    (-3,  3, -3,  3,  3, -3, -1, -1,  3,  3,  1, -3),  # u = 10
    (-3, -1, -3, -1, -1, -3,  3,  3, -1, -1,  1, -3),  # u = 11
    (-3, -1,  3, -3, -3, -1, -3,  1, -1, -3,  3,  3),  # u = 12
    (-3,  1, -1, -1,  3,  3, -3, -1, -1, -3, -1, -3),  # u = 13
    ( 1,  3, -3,  1,  3,  3,  3,  1, -1,  1, -1,  3),  # u = 14
    (-3,  1,  3, -1, -1, -3, -3, -1, -1,  3,  1, -3),  # u = 15
    (-1, -1, -1, -1,  1, -3, -1,  3,  3, -1, -3,  1),  # u = 16
    (-1,  1,  1, -1,  1,  3,  3, -1, -1, -3,  1, -3),  # u = 17
    (-3,  1,  3,  3, -1, -1, -3,  3,  3, -3,  3, -3),  # u = 18
    (-3, -3,  3, -3, -1,  3,  3,  3, -1, -3,  1, -3),  # u = 19
    ( 3,  1,  3,  1,  3, -3, -1,  1,  3,  1, -1, -3),  # u = 20
    (-3,  3,  1,  3, -3,  1,  1,  1,  1,  3, -3,  3),  # u = 21
    (-3,  3,  3,  3, -1, -3, -3, -1, -3,  1,  3, -3),  # u = 22
    ( 3, -1, -3,  3, -3, -1,  3,  3,  3, -3, -1, -3),  # u = 23
    (-3, -1,  1, -3,  1,  3,  3,  3, -1, -3,  3,  3),  # u = 24
    (-3,  3,  1, -1,  3,  3, -3,  1, -1,  1, -1,  1),  # u = 25
    (-1,  1,  3, -3,  1, -1,  1, -1, -1, -3,  1, -1),  # u = 26
    (-3, -3,  3,  3,  3, -3, -1,  1, -3,  3,  1, -3),  # u = 27
    ( 1, -1,  3,  1,  1, -1, -1, -1,  1,  3, -3,  1),  # u = 28
    (-3,  3, -3,  3, -3, -3,  3, -1, -1,  1,  3, -3),  # u = 29
)
PUCCH_PHI_12_SHA256 = "1453c5991eaa8d6beee392cb0d37d5623ff6e00dec250e7f8f0b395a0784400b"


class PucchDecision(str, Enum):
    """Three-state PUCCH format 0 detector outcome: received, send again, or nothing heard."""

    RECEIVED = "received"
    SEND_AGAIN = "send_again"
    NOTHING_HEARD = "nothing_heard"


@dataclass(frozen=True)
class PucchFormat0Result:
    """Result of detecting a 1-bit HARQ-ACK on PUCCH format 0."""

    decision: PucchDecision
    ack: bool | None  # True = received, False = send again, None = nothing heard
    ack_metric: float  # normalized non-coherent correlation energy for m_cs = 6
    nack_metric: float  # normalized non-coherent correlation energy for m_cs = 0
    threshold: float  # detection threshold applied to max(ack_metric, nack_metric)
    noise_var: float  # noise variance per RE used to normalize the metrics (known or estimated)
    n_symbols: int  # 1 or 2 PUCCH OFDM symbols


# --------------------------------------------------------------------------- internal validation


def _check_group(group_u: int) -> int:
    u = _positive_int(group_u, "group_u", 0)
    _require(u < NUM_SEQUENCE_GROUPS, f"group_u must be in [0, {NUM_SEQUENCE_GROUPS - 1}], got {u}")
    return u


def _check_shift_index(value: int, name: str) -> int:
    idx = _positive_int(value, name, 0)
    _require(idx < PUCCH_SEQUENCE_LENGTH, f"{name} must be in [0, {PUCCH_SEQUENCE_LENGTH - 1}], got {idx}")
    return idx


def _check_n_symbols(n_symbols: int) -> int:
    n = _positive_int(n_symbols, "n_symbols", 1)
    _require(n in (1, 2), f"PUCCH format 0 supports 1 or 2 OFDM symbols, got {n}")
    return n


def _normalize_n_cs(n_cs: int | tuple[int, ...], n_symbols: int) -> tuple[int, ...]:
    if isinstance(n_cs, (tuple, list)):
        _require(len(n_cs) == n_symbols, f"n_cs tuple length ({len(n_cs)}) must match n_symbols ({n_symbols})")
        return tuple(_positive_int(v, "n_cs", 0) % PUCCH_SEQUENCE_LENGTH for v in n_cs)
    val = _positive_int(n_cs, "n_cs", 0) % PUCCH_SEQUENCE_LENGTH
    return (val,) * n_symbols


def _check_ack_bit(ack: bool | int) -> int:
    if isinstance(ack, bool):
        return int(ack)
    if isinstance(ack, (int, np.integer)) and int(ack) in (0, 1):
        return int(ack)
    raise ValueError(f"ack must be bool or 0/1 integer, got {ack!r}")


# ------------------------------------------------------- 1. TS 38.211 5.2.2 / 6.3.2.3 sequences


def harq_ack_to_mcs(ack: bool | int) -> int:
    """Map 1-bit HARQ-ACK to cyclic shift offset ``m_cs`` per TS 38.213 Table 9.2.3-3 (0 -> 0, 1 -> 6)."""
    return HARQ_ACK_ACK_MCS if _check_ack_bit(ack) == 1 else HARQ_ACK_NACK_MCS


def pucch_base_sequence(group_u: int) -> np.ndarray:
    """Length-12 low-PAPR base sequence ``r_bar_(u,0)(n) = exp(j * phi(n) * pi / 4)`` (TS 38.211 5.2.2.2)."""
    u = _check_group(group_u)
    phi = np.array(PUCCH_PHI_12[u], dtype=np.float64)
    return _frozen_array(np.exp(1j * phi * (math.pi / 4.0)), np.complex128)


def pucch_n_cs(n_id: int, slot: int, symbol: int) -> int:
    """Cyclic-shift hopping offset ``n_cs(n_s,f^mu, l)`` (TS 38.211 6.3.2.2.2), reusing ``gold_sequence``."""
    nid = _positive_int(n_id, "n_id", 0)
    _require(nid <= MAX_HOPPING_ID, f"n_id must be in [0, {MAX_HOPPING_ID}], got {nid}")
    s_idx = _positive_int(slot, "slot", 0)
    sym_idx = _positive_int(symbol, "symbol", 0)
    _require(sym_idx < SYMBOLS_PER_SLOT, f"symbol must be in [0, {SYMBOLS_PER_SLOT - 1}], got {sym_idx}")
    offset = 8 * SYMBOLS_PER_SLOT * s_idx + 8 * sym_idx
    bits = gold_sequence(offset + 8, nid)[offset : offset + 8]
    return int(sum(int(bits[m]) << m for m in range(8)))


def pucch_cyclic_shift_sequence(group_u: int, cyclic_shift: int) -> np.ndarray:
    """Cyclically shifted length-12 sequence ``exp(j * 2*pi*(shift mod 12)*n / 12) * r_bar_(u,0)(n)``."""
    base = pucch_base_sequence(group_u)
    shift = _positive_int(cyclic_shift, "cyclic_shift", 0) % PUCCH_SEQUENCE_LENGTH
    alpha = (2.0 * math.pi * shift) / PUCCH_SEQUENCE_LENGTH
    n = np.arange(PUCCH_SEQUENCE_LENGTH, dtype=np.float64)
    return _frozen_array(np.exp(1j * alpha * n) * base, np.complex128)


def encode_pucch_format0_harq_ack(
    ack: bool | int,
    *,
    group_u: int = 0,
    m0: int = 0,
    n_symbols: int = 1,
    n_cs: int | tuple[int, ...] = 0,
) -> np.ndarray:
    """Generate PUCCH format 0 sequence(s) for 1-bit HARQ-ACK (TS 38.211 6.3.2.3, TS 38.213 9.2.3).

    Returns a read-only ``complex128`` unit-amplitude array of shape ``(12,)`` for ``n_symbols=1``
    or ``(12, 2)`` for ``n_symbols=2``.
    """
    m_cs = harq_ack_to_mcs(ack)
    u = _check_group(group_u)
    m0_val = _check_shift_index(m0, "m0")
    n_sym = _check_n_symbols(n_symbols)
    ncs_per_sym = _normalize_n_cs(n_cs, n_sym)

    cols = [
        pucch_cyclic_shift_sequence(u, (m0_val + m_cs + ncs_val) % PUCCH_SEQUENCE_LENGTH)
        for ncs_val in ncs_per_sym
    ]
    if n_sym == 1:
        return cols[0]
    return _frozen_array(np.column_stack(cols), np.complex128)


# ---------------------------------------------- 2. Three-state detector with stated threshold


def detection_threshold(
    n_symbols: int = 1,
    *,
    false_alarm_target: float = DEFAULT_FALSE_ALARM_TARGET,
    known_noise_var: bool = True,
) -> float:
    """Compute the detection threshold for ``max(T_ack, T_nack)`` at a given DTX false-alarm target.

    Under noise-only (DTX), the two orthogonal matched-filter energies ``T_ack`` and ``T_nack`` are
    independent:
    - When ``known_noise_var=True``, ``2 * T_h ~ chi^2_(2 * n_symbols)``, so the per-hypothesis
      tail probability is ``p = 1 - sqrt(1 - false_alarm_target)``:
      - ``n_symbols=1``: ``P(T_h > tau) = exp(-tau)`` -> ``tau = -ln(p)`` (``5.2958`` at 1% FA);
      - ``n_symbols=2``: ``P(T_h > tau) = (1 + tau) * exp(-tau)``, solved by bisection
        (``7.4273`` at 1% FA).
    - When ``known_noise_var=False`` (CFAR estimated from the 10 orthogonal unused cyclic shifts),
      ``T_h / n_symbols ~ F_(2 * n_symbols, 20 * n_symbols)``:
      - ``n_symbols=1``: ``P(T_h > tau) = (1 + tau / 10)^(-10)`` -> ``tau = 10 * (p^(-1/10) - 1)``
        (``6.9822`` at 1% FA);
      - ``n_symbols=2``: ``T_h = 2 * F_(4, 40)``, exact survival ``(1 + u)^(-21) * (1 + 21 * u)``
        with ``u = tau / 20``, solved by bisection (``8.7436`` at 1% FA).
    """
    n_sym = _check_n_symbols(n_symbols)
    _require(isinstance(known_noise_var, bool), "known_noise_var must be a bool")
    p_fa = _real_scalar(false_alarm_target, "false_alarm_target", positive=True)
    _require(p_fa < 1.0, f"false_alarm_target must be in (0, 1), got {p_fa}")

    # Per-hypothesis tail probability p such that 1 - (1 - p)^2 = p_fa.
    p_single = 1.0 - math.sqrt(1.0 - p_fa)

    if known_noise_var:
        if n_sym == 1:
            return -math.log(p_single)
        # Solve (1 + tau) * exp(-tau) = p_single (strictly decreasing on tau >= 0).
        lo, hi = 0.0, 2.0 - 2.0 * math.log(p_single)
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            if (1.0 + mid) * math.exp(-mid) > p_single:
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    if n_sym == 1:
        return 10.0 * (p_single ** (-0.1) - 1.0)

    # n_sym == 2: T_h = 2 * F_(4, 40), survival = (1 + u)^(-21) * (1 + 21 * u) with u = tau / 20.
    def _two_sym_cfar_sf(t: float) -> float:
        u = t / 20.0
        return ((1.0 + u) ** -21.0) * (1.0 + 21.0 * u)

    lo, hi = 0.0, 1.0
    while _two_sym_cfar_sf(hi) > p_single:
        hi *= 2.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _two_sym_cfar_sf(mid) > p_single:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def detect_pucch_format0_harq_ack(
    received,
    *,
    group_u: int = 0,
    m0: int = 0,
    n_cs: int | tuple[int, ...] = 0,
    noise_var: float | None = None,
    false_alarm_target: float = DEFAULT_FALSE_ALARM_TARGET,
    threshold: float | None = None,
) -> PucchFormat0Result:
    """Detect 1-bit HARQ-ACK on PUCCH format 0: ``received``, ``send_again``, or ``nothing_heard``.

    Uses non-coherent matched-filter correlation energy across the 1 or 2 PUCCH symbols (invariant
    to an unknown constant channel phase per symbol):
    ``E_h = sum_l |<y_l, s_(h,l)>|^2 / 12``.

    - If ``noise_var`` is supplied (known ``N0`` per RE), metrics are ``E_h / noise_var``.
    - If ``noise_var is None``, noise power per RE is estimated from the 10 orthogonal unused cyclic
      shifts of the same base sequence (CFAR).
    - If ``max(ack_metric, nack_metric) < threshold`` (or on an exact tie), returns
      ``PucchDecision.NOTHING_HEARD`` with ``ack=None`` instead of guessing.
    """
    u = _check_group(group_u)
    m0_val = _check_shift_index(m0, "m0")
    arr = np.asarray(received)
    _require(arr.size >= 1 and arr.dtype.kind in "iufc", "received must be a non-empty numeric array")
    _require(bool(np.all(np.isfinite(arr))), "received must contain only finite values")
    if arr.ndim == 1:
        _require(arr.size == PUCCH_SEQUENCE_LENGTH, f"1-D received must have length 12, got {arr.size}")
        grid = arr.astype(np.complex128, copy=False)[:, None]
        n_sym = 1
    elif arr.ndim == 2:
        _require(
            arr.shape[0] == PUCCH_SEQUENCE_LENGTH and arr.shape[1] in (1, 2),
            f"2-D received must have shape (12, 1) or (12, 2), got {arr.shape}",
        )
        grid = arr.astype(np.complex128, copy=False)
        n_sym = arr.shape[1]
    else:
        raise ValueError(f"received must be 1-D (12,) or 2-D (12, 1|2), got {arr.ndim}-D")

    ncs_per_sym = _normalize_n_cs(n_cs, n_sym)
    known_n0 = noise_var is not None
    if known_n0:
        n0_used = _real_scalar(noise_var, "noise_var", positive=True)
    if threshold is not None:
        thresh = _real_scalar(threshold, "threshold", positive=True)
    else:
        thresh = detection_threshold(
            n_symbols=n_sym,
            false_alarm_target=false_alarm_target,
            known_noise_var=known_n0,
        )

    # Correlate against all 12 orthogonal cyclic shifts per symbol (base * exp(j 2pi m n / 12)).
    base = pucch_base_sequence(u)
    nack_energy = 0.0
    ack_energy = 0.0
    noise_energy = 0.0
    for sym_idx, ncs_val in enumerate(ncs_per_sym):
        # Since r^(m)[n] = exp(+j 2pi m n / 12) * base[n],
        # sum_n (y[n] * conj(base[n])) * exp(-j 2pi m n / 12) / sqrt(12) = <y, r^(m)> / sqrt(12).
        corr_power = np.abs(np.fft.fft(grid[:, sym_idx] * np.conj(base), norm="ortho")) ** 2
        idx_nack = (m0_val + HARQ_ACK_NACK_MCS + ncs_val) % PUCCH_SEQUENCE_LENGTH
        idx_ack = (m0_val + HARQ_ACK_ACK_MCS + ncs_val) % PUCCH_SEQUENCE_LENGTH
        nack_energy += float(corr_power[idx_nack])
        ack_energy += float(corr_power[idx_ack])
        noise_mask = np.ones(PUCCH_SEQUENCE_LENGTH, dtype=bool)
        noise_mask[idx_nack] = False
        noise_mask[idx_ack] = False
        noise_energy += float(np.sum(corr_power[noise_mask]))

    if not known_n0:
        n0_used = noise_energy / (10.0 * n_sym)
        if n0_used <= 1e-24 * max(ack_energy, nack_energy):
            if max(ack_energy, nack_energy) == 0.0:
                return PucchFormat0Result(
                    decision=PucchDecision.NOTHING_HEARD,
                    ack=None,
                    ack_metric=0.0,
                    nack_metric=0.0,
                    threshold=thresh,
                    noise_var=0.0,
                    n_symbols=n_sym,
                )
            ack_m = math.inf if ack_energy > 0.0 else 0.0
            nack_m = math.inf if nack_energy > 0.0 else 0.0
            if ack_energy > nack_energy and not math.isclose(ack_energy, nack_energy, rel_tol=1e-12):
                dec, ack_out = PucchDecision.RECEIVED, True
            elif nack_energy > ack_energy and not math.isclose(ack_energy, nack_energy, rel_tol=1e-12):
                dec, ack_out = PucchDecision.SEND_AGAIN, False
            else:
                dec, ack_out = PucchDecision.NOTHING_HEARD, None
            return PucchFormat0Result(
                decision=dec,
                ack=ack_out,
                ack_metric=ack_m,
                nack_metric=nack_m,
                threshold=thresh,
                noise_var=0.0,
                n_symbols=n_sym,
            )

    ack_metric = ack_energy / n0_used
    nack_metric = nack_energy / n0_used
    best = max(ack_metric, nack_metric)
    if best < thresh or math.isclose(ack_metric, nack_metric, rel_tol=1e-12, abs_tol=1e-15):
        decision, ack_val = PucchDecision.NOTHING_HEARD, None
    elif ack_metric > nack_metric:
        decision, ack_val = PucchDecision.RECEIVED, True
    else:
        decision, ack_val = PucchDecision.SEND_AGAIN, False

    return PucchFormat0Result(
        decision=decision,
        ack=ack_val,
        ack_metric=ack_metric,
        nack_metric=nack_metric,
        threshold=thresh,
        noise_var=n0_used,
        n_symbols=n_sym,
    )
