"""Signal Journey (#2326, SJ-1 to SJ-4): one message followed through the link, every stage's data kept.

``run_signal_journey`` sends a text or a small picture through the existing models and returns one read-only record: what
entered and what left each stage, what arrived, and how many message bits were wrong. A screen can then show any stage at
any level of detail without running the link again. ``trace_bit`` follows one message bit from end to end.

``STAGES`` is the single description of the chain, in order. ``JourneySettings.code_rate`` switches error repair on. Without
it the message goes on the air as it is, and the stages with ``coding=True`` (CRC, LDPC, rate matching, scrambling and
their inverses) are left out of ``JourneyRun.stages``, so a screen can show that they were skipped. Their explanations are
in ``signal_journey_text``.

Every stage's numbers come from the ``nr_*`` and ``tr38901_tdl`` modules; no formula is repeated here. The noise level is
set directly as Es/N0. Path loss (``tr38901_large_scale``) is not applied, and the receiver is told the noise level and the
message length. Without a control message it is also told the modulation, the grid and the code, and the transport block
is the message with zeros added until its code blocks are equal.

``JourneySettings.control`` sends a control message (DCI format 1_0, ``nr_dci``) ahead of each data transmission. The
receiver then learns the resource blocks, the MCS, the transport block size and the redundancy version from it alone, and
if it is lost the data is not decoded. Simplified: the control message has a slot of its own just before the data instead
of the first symbols of the same slot, and the receiver knows where to look instead of searching. Noise can pass the
control message's check about once in two million tries. If that names another allocation or MCS, it counts as lost.

With ``max_transmissions`` above 1, a failed check is followed by another transmission of different repair bits, and the
receiver adds what arrived to what it already had (HARQ). Each transmission is a complete ``JourneyRun``. The request to
send again is assumed to arrive without error, unless ``JourneySettings.answer`` sends it too: the phone then answers each
downlink transmission over the air (PUCCH format 0, ``nr_pucch``), and the base station acts on what it heard, right or
wrong. Simplified: the answer has a slot of its own, meets the same channel and noise level as the data, and the base
station knows the noise level.

``JourneySettings.uplink`` turns the link around: the phone (UE) transmits and the base station (gNB) receives. The data
path is the same apart from its clauses, listed in ``UPLINK_STAGES``, and its pilots, which have their two symbols to
themselves. ``dft_spreading`` adds transform precoding (``nr_transform_precoding``), which lowers the signal's peaks. The
receiver then weighs each subcarrier by its strength (MMSE) before undoing the spreading. With ``control``, the base
station first sends the phone a grant (DCI format 0_0) over the downlink, simplified as above. A phone that misses it sends
nothing. Uplink data needs no answer of this kind, because the base station simply grants another transmission.

Differs from ``nr_ofdm_phy.simulate_ofdm_link``: that function pools the error count of random bits over many channels;
this one keeps one run of a chosen message, stage by stage.

Synthetic, unclassified, educational only (``IP_BOUNDARY.md``): fictional links and no conformance or real-network
performance claim.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
import math
from types import MappingProxyType
from typing import Any, Mapping

import numpy as np

from sensor_scenario_studio.comms.nr_coding_chain import (
    attach_tb_crc,
    check_tb_crc,
    deinterleave_llrs,
    descramble_llrs,
    interleave_bits,
    pdsch_scrambling_init,
    rejoin_code_blocks,
    scramble_bits,
    segment_code_blocks,
)
from sensor_scenario_studio.comms.nr_dci import (
    Dci1_0DecodeResult,
    DciFormat0_0,
    DciFormat1_0,
    decode_dci_0_0,
    decode_dci_1_0,
    encode_dci_0_0,
    encode_dci_1_0,
    lookup_mcs,
)
from sensor_scenario_studio.comms.nr_ldpc import ldpc_encode_code_blocks
from sensor_scenario_studio.comms.nr_link_to_system import (
    DEFAULT_RV_SEQUENCE,
    MCS_TABLE_64QAM,
    MCS_TABLE_64QAM_SPREAD,
    MCS_TABLE_256QAM,
    Allocation,
    CodeBlocks,
    rate_match_order,
    segment_transport_block,
    transport_block_size,
)
from sensor_scenario_studio.comms.nr_ofdm_phy import (
    FFT_SIZES,
    SUBCARRIERS_PER_RB,
    Modulation,
    OfdmConfig,
    _snr_db,
    add_awgn,
    data_elements,
    equalize,
    evm_rms,
    ls_channel_estimate,
    ofdm_demodulate,
    ofdm_modulate,
    qam_hard_demap,
    qam_map,
    resource_grid_from_bits,
    transmit_through_tdl,
)
from sensor_scenario_studio.comms.nr_pucch import (
    NUM_SEQUENCE_GROUPS,
    PucchFormat0Result,
    detect_pucch_format0_harq_ack,
    encode_pucch_format0_harq_ack,
    pucch_n_cs,
)
from sensor_scenario_studio.comms.nr_soft_receiver import (
    PUNCTURED_COLUMNS,
    base_graph_array,
    decode_ldpc,
    decoder_input,
    qam_soft_demap,
    recover_soft_bits,
    select_bits,
)
from sensor_scenario_studio.comms.nr_transform_precoding import (
    inverse_transform_precode,
    is_valid_transform_precoding_rb,
    measure_waveform_papr,
    transform_precode,
)
from sensor_scenario_studio.comms.tr38901_tdl import (
    TdlProfile,
    _frozen_array,
    _positive_int,
    _real_scalar,
    _require,
    draw_tdl_realization,
    max_doppler_hz,
    tdl_power_delay_profile,
)


MAX_PAYLOAD_BYTES = 4096  # a page of text or a 64 x 64 picture: enough to see, small enough to draw
SMALLEST_TRANSPORT_BLOCK = 24  # bits (TS 38.214 Table 5.1.3.2-1)
RETRANSMISSION_SLOTS = 8  # from one transmission to the next: time to decode, ask and be scheduled (illustrative)
ANSWER_SLOTS = 4  # from a transmission to the phone's answer: time to decode (illustrative)
ANSWER_SYMBOLS = (12, 13)  # the last two of the slot
_MOST_RESOURCE_BLOCKS = 3 * FFT_SIZES[-1] // (4 * SUBCARRIERS_PER_RB)  # a quarter of the FFT stays empty
_USER, _CELL = 1, 1  # one fictional user in one fictional cell
_SCRAMBLING_INIT = pdsch_scrambling_init(rnti=_USER, n_id=_CELL)
CONTROL_CHOICES = ANSWER_CHOICES = ("sent", "withheld")
AGGREGATION_LEVEL = 4  # control channel elements given to one control message
CONTROL_BITS = AGGREGATION_LEVEL * 108  # 6 resource element groups of 9 data elements, in QPSK (TS 38.211 7.3.2.1)


# --------------------------------------------------------------------------------------------------- the chain


@dataclass(frozen=True)
class Stage:
    """One action block of the chain. ``receives`` and ``produces`` name the object flows at its two ends."""

    id: str
    title: str
    group: str  # leadership view: package, protect, on_air, cross_air or recover
    side: str  # transmitter, channel or receiver
    receives: str
    produces: str
    clause: str
    source: str  # the function that does the work, as module.function
    coding: bool = False  # part of error repair: used only when a code rate is set
    spreading: bool = False  # uplink only: used only with dft_spreading


STAGES: tuple[Stage, ...] = (
    Stage("source_bits", "Source to bits", "package", "transmitter", "message", "message bits", "",
          "signal_journey.message_to_bits"),
    Stage("crc_blocks", "Attach CRC, split into blocks", "protect", "transmitter", "message bits", "code blocks",
          "TS 38.212 7.2.1-7.2.3", "nr_coding_chain.segment_code_blocks", coding=True),
    Stage("ldpc_encode", "LDPC encode", "protect", "transmitter", "code blocks", "coded bits", "TS 38.212 7.2.4",
          "nr_ldpc.ldpc_encode_code_blocks", coding=True),
    Stage("rate_match", "Rate match and interleave", "protect", "transmitter", "coded bits", "codeword",
          "TS 38.212 5.4.2", "nr_soft_receiver.select_bits", coding=True),
    Stage("scramble", "Scramble", "protect", "transmitter", "codeword", "scrambled bits", "TS 38.211 7.3.1.1",
          "nr_coding_chain.scramble_bits", coding=True),
    Stage("qam_map", "Map bits to symbols", "on_air", "transmitter", "scrambled bits", "symbols",
          "TS 38.211 5.1.3-5.1.6", "nr_ofdm_phy.qam_map"),
    Stage("resource_grid", "Fill the resource grid", "on_air", "transmitter", "symbols", "grid",
          "TS 38.211 7.3.1.6, 7.4.1.1", "nr_ofdm_phy.resource_grid_from_bits"),
    Stage("ofdm_modulate", "IFFT and cyclic prefix", "on_air", "transmitter", "grid", "waveform", "TS 38.211 5.3.1",
          "nr_ofdm_phy.ofdm_modulate"),
    Stage("fading", "Echoes and Doppler", "cross_air", "channel", "waveform", "faded waveform", "TR 38.901 7.7.2",
          "nr_ofdm_phy.transmit_through_tdl"),
    Stage("noise", "Receiver noise", "cross_air", "channel", "faded waveform", "received waveform", "",
          "nr_ofdm_phy.add_awgn"),
    Stage("ofdm_demodulate", "Remove prefix, FFT", "recover", "receiver", "received waveform", "received grid",
          "TS 38.211 5.3.1", "nr_ofdm_phy.ofdm_demodulate"),
    Stage("equalize", "Estimate and equalize", "recover", "receiver", "received grid", "equalized symbols", "",
          "nr_ofdm_phy.equalize"),
    Stage("demap", "Decide the bits", "recover", "receiver", "equalized symbols", "received bits",
          "TS 38.211 5.1.3-5.1.6", "nr_ofdm_phy.qam_hard_demap"),
    Stage("undo_matching", "Descramble, undo rate matching", "recover", "receiver", "received bits",
          "received coded bits", "TS 38.212 5.4.2", "nr_soft_receiver.recover_soft_bits", coding=True),
    Stage("ldpc_decode", "LDPC decode", "recover", "receiver", "received coded bits", "decoded blocks",
          "TS 38.212 5.3.2", "nr_soft_receiver.decode_ldpc", coding=True),
    Stage("crc_check", "Check the CRC, rejoin", "recover", "receiver", "decoded blocks", "decoded bits",
          "TS 38.212 7.2.1-7.2.3", "nr_coding_chain.check_tb_crc", coding=True),
    Stage("message", "Bits to message", "recover", "receiver", "decoded bits", "received message", "",
          "signal_journey.bits_to_message"),
)
STAGE_BY_ID: Mapping[str, Stage] = MappingProxyType({stage.id: stage for stage in STAGES})


def _uplink_stages() -> tuple[Stage, ...]:
    """``STAGES`` with the uplink's clauses, and the two spreading stages in their places."""
    changes = {
        "crc_blocks": {"clause": "TS 38.212 6.2.1-6.2.3"},
        "ldpc_encode": {"clause": "TS 38.212 6.2.4"},
        "scramble": {"clause": "TS 38.211 6.3.1.1"},
        "resource_grid": {"clause": "TS 38.211 6.3.1.6, 6.4.1.1", "receives": "spread symbols"},
        "demap": {"receives": "despread symbols"},
        "crc_check": {"clause": "TS 38.212 6.2.1-6.2.3"},
    }
    extra = {
        "qam_map": Stage("spread", "Spread over all tones", "on_air", "transmitter", "symbols", "spread symbols",
                         "TS 38.211 6.3.1.4", "nr_transform_precoding.transform_precode", spreading=True),
        "equalize": Stage("despread", "Undo the spreading", "recover", "receiver", "equalized symbols",
                          "despread symbols", "TS 38.211 6.3.1.4",
                          "nr_transform_precoding.inverse_transform_precode", spreading=True),
    }
    chain = []
    for stage in STAGES:
        chain.append(replace(stage, **changes.get(stage.id, {})))
        if stage.id in extra:
            chain.append(extra[stage.id])
    return tuple(chain)


UPLINK_STAGES: tuple[Stage, ...] = _uplink_stages()


# ------------------------------------------------------------------------------------------------ the message


def message_to_bits(message: str | np.ndarray) -> np.ndarray:
    """Bits of a text (UTF-8) or of a 2-D ``uint8`` picture (row by row), most significant bit of each byte first."""
    if isinstance(message, str):
        try:
            raw = message.encode("utf-8")
        except UnicodeEncodeError as exc:  # a lone surrogate
            raise ValueError("the text cannot be written as UTF-8") from exc
    else:
        picture = np.asarray(message)
        _require(picture.ndim == 2 and picture.dtype == np.uint8, "message must be text or a 2-D uint8 picture")
        raw = picture.tobytes()
    _require(1 <= len(raw) <= MAX_PAYLOAD_BYTES, f"the message must hold 1 to {MAX_PAYLOAD_BYTES} bytes")
    return np.unpackbits(np.frombuffer(raw, dtype=np.uint8)).astype(np.int8)


def bits_to_message(bits: np.ndarray, shape: tuple[int, int] | None = None) -> str | np.ndarray:
    """Inverse of ``message_to_bits``: a picture of ``shape``, or text with undecodable bytes shown as U+FFFD."""
    raw = np.packbits(np.asarray(bits, dtype=np.uint8))
    if shape is None:
        return raw.tobytes().decode("utf-8", errors="replace")
    return _frozen_array(raw.reshape(shape), np.uint8)


def sample_picture() -> np.ndarray:
    """A 24 x 24 synthetic picture: a sun over hills, so a wrong pixel is easy to spot."""
    y, x = np.mgrid[0:24, 0:24]
    picture = 200 - 3 * y
    picture[(x - 17) ** 2 + (y - 6) ** 2 <= 12] = 255
    picture[y > 15 + 3 * np.sin(x / 3.5)] = 90
    picture[y > 19 + 2 * np.cos(x / 4.0)] = 40
    return _frozen_array(picture, np.uint8)


# ------------------------------------------------------------------------------------------------- one run


@dataclass(frozen=True)
class JourneySettings:
    """What the learner can change. ``tdl_profile=None`` sends the waveform through noise alone.

    ``code_rate`` is the largest share of the sent bits that may be message: 0.5 sends at least one repair bit per message
    bit. ``None`` sends the message without error repair, and then only once: without a check the receiver cannot know that
    it should ask again. ``max_transmissions`` counts the first one.

    ``control`` needs a code rate. ``None`` tells the receiver how to read the data. "sent" lets it learn that from a control
    message, and takes the modulation's highest MCS table row within ``code_rate``. "withheld" schedules the same data but
    does not send the control message.

    ``uplink`` lets the phone transmit and the base station receive. ``dft_spreading`` needs it, and rounds the resource
    blocks up to a count the standard allows with it. On the uplink, ``control`` is the grant that lets the phone send. It
    cannot ask for 256QAM.

    ``answer`` needs a code rate and the downlink. ``None`` tells the base station the result of each check. "sent" makes it
    listen for the phone's answer instead, and "withheld" makes it listen while the answer is not sent.
    """

    modulation: Modulation = Modulation.QPSK
    es_n0_db: float = 15.0
    tdl_profile: TdlProfile | None = TdlProfile.TDL_A
    delay_spread_s: float = 100e-9
    speed_m_s: float = 1.0
    carrier_hz: float = 3.5e9
    mu: int = 1
    seed: int = 2027  # a mild fade: the sample messages arrive with a few errors, which is what coding is for
    code_rate: float | None = None
    max_transmissions: int = 1
    control: str | None = None
    uplink: bool = False
    dft_spreading: bool = False
    answer: str | None = None

    def __post_init__(self) -> None:
        set_ = object.__setattr__
        set_(self, "modulation", Modulation(self.modulation))
        set_(self, "es_n0_db", _snr_db(self.es_n0_db))
        set_(self, "tdl_profile", None if self.tdl_profile is None else TdlProfile(self.tdl_profile))
        set_(self, "delay_spread_s", _real_scalar(self.delay_spread_s, "delay_spread_s", positive=True))
        set_(self, "speed_m_s", _real_scalar(self.speed_m_s, "speed_m_s", non_negative=True))
        set_(self, "carrier_hz", _real_scalar(self.carrier_hz, "carrier_hz", positive=True))
        set_(self, "mu", _positive_int(self.mu, "mu", 0))
        set_(self, "seed", _positive_int(self.seed, "seed", 0))
        if self.code_rate is not None:
            rate = _real_scalar(self.code_rate, "code_rate", positive=True)
            _require(rate < 1.0, "code_rate must be below 1")
            set_(self, "code_rate", rate)
        set_(self, "max_transmissions", _positive_int(self.max_transmissions, "max_transmissions", 1))
        _require(self.max_transmissions <= len(DEFAULT_RV_SEQUENCE),
                 f"max_transmissions must be at most {len(DEFAULT_RV_SEQUENCE)}")
        if self.control is not None:
            _require(self.control in CONTROL_CHOICES, f"control must be None or one of {CONTROL_CHOICES}")
            _require(self.code_rate is not None, "a control message describes coded data: set code_rate")
            _require(not (self.uplink and self.modulation is Modulation.QAM256),
                     "an uplink grant in DCI format 0_0 cannot ask for 256QAM; use 64QAM or less")
        _require(isinstance(self.uplink, bool) and isinstance(self.dft_spreading, bool),
                 "uplink and dft_spreading must be True or False")
        _require(self.uplink or not self.dft_spreading, "dft_spreading is for the uplink: set uplink")
        if self.answer is not None:
            _require(self.answer in ANSWER_CHOICES, f"answer must be None or one of {ANSWER_CHOICES}")
            _require(self.code_rate is not None, "the phone answers with the result of its check: set code_rate")
            _require(not self.uplink, "the phone answers messages sent to it: leave uplink off")

    @property
    def chain(self) -> tuple[Stage, ...]:
        """Every stage of this direction in order, those this run skips included."""
        return UPLINK_STAGES if self.uplink else STAGES

    @property
    def ends(self) -> tuple[str, str]:
        """(who transmits, who receives)."""
        ends = "base station (gNB)", "phone (UE)"
        return ends[::-1] if self.uplink else ends

    def changes_from(self, other: "JourneySettings") -> tuple[str, ...]:
        """Names of the settings that differ, for a side-by-side comparison."""
        return tuple(f.name for f in fields(self) if getattr(self, f.name) != getattr(other, f.name))


@dataclass(frozen=True, eq=False)
class StageData:
    """What entered and what left one stage. ``facts`` holds the few numbers worth stating beside it.

    Bits of several code blocks are joined end to end, without the filler bits that are never sent. Real numbers are
    log-likelihood ratios: above 0 means "probably 0", below 0 "probably 1", and the size says how surely.
    """

    before: Any
    after: Any
    facts: Mapping[str, float | int]


@dataclass(frozen=True)
class JourneyCoding:
    """How one message was protected."""

    blocks: CodeBlocks
    transport_bits: int  # message and the zeros added to it, without the CRC
    sent_bits: tuple[int, ...]  # bits on the air for each code block; empty if the phone stayed silent
    accepted: bool  # the CRCs match at the receiver
    transmission: int = 1  # 1 for the first
    redundancy_version: int = 0  # which part of the coded bits this transmission sent


@dataclass(frozen=True, eq=False)
class JourneyControl:
    """The control message of one transmission, always from the base station to the phone.

    Arrays are read-only and None when it was withheld.
    """

    grant: DciFormat1_0 | DciFormat0_0  # what the base station scheduled
    received: DciFormat1_0 | DciFormat0_0 | None  # what the phone read, or None if lost
    payload_bits: int
    coded_bits: np.ndarray | None  # on the air
    llrs: np.ndarray | None  # at the receiver, one per coded bit
    equalized: np.ndarray | None

    @property
    def lost(self) -> bool:
        return self.received is None

    @property
    def wrong_bits_before_repair(self) -> int | None:
        return None if self.llrs is None else int(np.count_nonzero((self.llrs < 0.0) != self.coded_bits))


@dataclass(frozen=True, eq=False)
class JourneyAnswer:
    """The phone's answer to one downlink transmission, and what the base station made of it.

    Arrays are read-only, one column for each OFDM symbol. ``on_air`` is None when nothing was sent.
    """

    given: bool | None  # True: received. False: send again. None: the phone heard no control message, so has no answer
    heard: PucchFormat0Result  # heard.ack is True, False, or None for nothing heard
    on_air: np.ndarray | None
    at_receiver: np.ndarray

    @property
    def understood(self) -> bool:
        """The base station knows what the phone meant, its silence included."""
        return self.heard.ack is self.given


@dataclass(frozen=True, eq=False)
class JourneyRun:
    """One finished journey. Arrays are read-only. ``stages`` has an entry for every stage this run used, and no other.

    ``coding`` is None without error repair. The received message is kept even when the check failed, to show the damage;
    a real receiver would discard it and ask again. ``earlier`` holds the failed transmissions before this one, oldest first,
    each a run of its own whose decoder used everything received up to then.

    When the control message was lost, the receiver does not know how to read what it hears: ``stages`` ends at the noise,
    ``received`` is None and every message bit counts as wrong. On the uplink it is the phone that lost its grant, so it
    sends nothing: ``transmitted`` is False and ``stages`` holds only the message bits.

    With ``answer``, the base station decides from what it heard. It may send a message again that the phone already has,
    or stop although the phone has nothing. ``delivered`` says which, and ``coding.accepted`` is about one transmission.
    """

    settings: JourneySettings
    config: OfdmConfig
    n_message_bits: int
    stages: Mapping[str, StageData]
    coding: JourneyCoding | None = None
    earlier: tuple["JourneyRun", ...] = ()
    control: JourneyControl | None = None
    answer: JourneyAnswer | None = None

    @property
    def delivered(self) -> bool:
        """A check has passed at the receiver, in this transmission or an earlier one."""
        return any(run.coding is not None and run.coding.accepted for run in self.transmissions)

    @property
    def transmissions(self) -> tuple["JourneyRun", ...]:
        """Every transmission in order, this one last."""
        return (*self.earlier, self)

    @property
    def transmitted(self) -> bool:
        """False when the phone had no grant and stayed silent."""
        return "qam_map" in self.stages

    @property
    def sent(self) -> str | np.ndarray:
        return self.stages["source_bits"].before

    @property
    def received(self) -> str | np.ndarray | None:
        return self.stages["message"].after if "message" in self.stages else None

    @property
    def wrong_bits(self) -> np.ndarray:
        """Indices of the message bits that arrived wrong. Padding is not counted."""
        if "message" not in self.stages:
            return np.arange(self.n_message_bits)
        return np.flatnonzero(self.stages["source_bits"].after != self.stages["message"].before)


@dataclass(frozen=True)
class BitTrace:
    """Where one message bit is at each step.

    With error repair the first bits of each code block are never sent and are worked out from the others, and a repeated
    transmission may leave out more. For a bit this transmission did not carry, ``on_air`` is False and the symbol fields describe the first symbol of the same code block instead. A bit sent more
    than once is followed at its first place. ``equalized_symbol`` and ``received`` are None when the control message was
    lost. ``subcarrier`` is None with DFT spreading: the symbol is then on every subcarrier of its OFDM symbol at once.
    ``positions`` gives the bit's index in every one-dimensional bit flow, by the names in ``STAGES``, or None where it is
    absent. When the phone stayed silent, everything after the message bits is None.
    """

    bit_index: int
    sent: int
    on_air: bool
    symbol_index: int | None
    bit_in_symbol: int | None
    subcarrier: int | None
    ofdm_symbol: int | None
    first_sample: int | None  # of its OFDM symbol, cyclic prefix included
    end_sample: int | None  # one past the last
    sent_symbol: complex | None
    equalized_symbol: complex | None
    received: int | None
    positions: Mapping[str, int | None]


def _smallest_config(
    n_bits: int, modulation: Modulation, mu: int, *, uplink: bool = False, spreading: bool = False
) -> OfdmConfig:
    """One slot with just enough resource blocks for ``n_bits``. A denser modulation therefore needs less spectrum."""
    n_rb = math.ceil(n_bits / (_config(1, mu, uplink).n_data_elements * modulation.bits_per_symbol))
    while spreading and n_rb < _MOST_RESOURCE_BLOCKS and not is_valid_transform_precoding_rb(n_rb):
        n_rb += 1
    return _config(n_rb, mu, uplink)


def _config(n_rb: int, mu: int, uplink: bool = False) -> OfdmConfig:
    _require(n_rb <= _MOST_RESOURCE_BLOCKS,
             "the message and its repair bits do not fit; use a shorter message, a higher code rate or a denser modulation")
    n_fft = next(n for n in FFT_SIZES if 0.75 * n >= n_rb * SUBCARRIERS_PER_RB)
    # Uplink pilots fill their symbols, so that spread data never shares a symbol with them.
    return OfdmConfig(mu=mu, n_rb=n_rb, n_fft=n_fft, **({"pilot_comb": 1} if uplink else {}))


@dataclass(frozen=True)
class _Plan:
    """How one transport block fills one slot: all that both ends must agree on, apart from the redundancy version."""

    config: OfdmConfig
    modulation: Modulation
    blocks: CodeBlocks
    transport_bits: int
    sent_bits: tuple[int, ...]


def _plan(config: OfdmConfig, modulation: Modulation, transport_bits: int, code_rate: float) -> _Plan:
    blocks = segment_transport_block(transport_bits, code_rate)
    symbols, extra = divmod(config.n_data_elements, blocks.n_blocks)  # the last blocks get the odd symbols (5.4.2.1)
    sent = ((symbols + (r >= blocks.n_blocks - extra)) * modulation.bits_per_symbol for r in range(blocks.n_blocks))
    return _Plan(config, modulation, blocks, transport_bits, tuple(sent))


def _scheduled_plan(n_rb: int, mcs_index: int, settings: JourneySettings) -> _Plan:
    """The plan a control message stands for. Both ends work it out from these numbers alone."""
    config, scheme = _config(n_rb, settings.mu, settings.uplink), lookup_mcs(mcs_index, _mcs_table(settings))
    _require(scheme is not None, "the control message names a reserved MCS")
    size = transport_block_size(Allocation.from_ofdm(config), scheme)
    return _plan(config, scheme.modulation, size, scheme.code_rate)


def _schedule(n_bits: int, settings: JourneySettings) -> tuple[_Plan, int]:
    """(plan, MCS index): the fewest resource blocks whose transport block holds the message."""
    rows = MCS_TABLES[_mcs_table(settings)]
    fitting = [row for row in rows if row.modulation is settings.modulation and row.code_rate <= settings.code_rate]
    if not fitting:
        least = min(row.code_rate for row in rows if row.modulation is settings.modulation)
        raise ValueError(f"with a control message, {settings.modulation.value} needs a code_rate of at least {least:.3f}")
    scheme = max(fitting, key=lambda row: row.code_rate)
    for n_rb in range(1, _MOST_RESOURCE_BLOCKS + 1):
        if settings.dft_spreading and not is_valid_transform_precoding_rb(n_rb):
            continue
        if transport_block_size(Allocation.from_ofdm(_config(n_rb, settings.mu, settings.uplink)), scheme) >= n_bits:
            break
    else:
        n_rb += 1  # refused with the same words as without a control message
    return _scheduled_plan(n_rb, scheme.index, settings), scheme.index


MCS_TABLES = {"64QAM": MCS_TABLE_64QAM, "256QAM": MCS_TABLE_256QAM, "64QAM spread": MCS_TABLE_64QAM_SPREAD}


def _mcs_table(settings: JourneySettings) -> str:
    """The table is agreed beforehand, not sent in the control message."""
    if settings.dft_spreading:
        return "64QAM spread"
    return "256QAM" if settings.modulation is Modulation.QAM256 else "64QAM"


@dataclass(frozen=True, eq=False)
class _Protected:
    """The coded message, ready to be sent as often as needed."""

    plan: _Plan
    buffers: np.ndarray
    flow: Mapping[str, tuple[Any, Any, dict[str, float | int]]]


def _join(parts) -> np.ndarray:
    return np.concatenate([np.asarray(part) for part in parts])


def _transport_block(bits: np.ndarray, code_rate: float) -> np.ndarray:
    """The message with as few zeros after it as give equal code blocks."""
    for size in range(max(bits.size, SMALLEST_TRANSPORT_BLOCK), bits.size + 512, 8):
        try:
            segment_transport_block(size, code_rate)
        except ValueError:
            continue
        return np.concatenate((bits, np.zeros(size - bits.size, dtype=bits.dtype)))
    raise ValueError("the message does not split into code blocks")


def _protect(bits: np.ndarray, settings: JourneySettings) -> tuple[_Protected, int | None]:
    """CRC, code blocks and LDPC: (coded message, MCS index if a control message will carry it)."""
    mcs_index = None
    if settings.control is None:
        transport = _transport_block(bits, settings.code_rate)
        size = attach_tb_crc(transport)[0].size
        config = _smallest_config(math.ceil(size / settings.code_rate), settings.modulation, settings.mu,
                                  uplink=settings.uplink, spreading=settings.dft_spreading)
        plan = _plan(config, settings.modulation, transport.size, settings.code_rate)
    else:
        plan, mcs_index = _schedule(bits.size, settings)
        transport = np.concatenate((bits, np.zeros(plan.transport_bits - bits.size, dtype=bits.dtype)))
    blocks = plan.blocks
    cut = segment_code_blocks(attach_tb_crc(transport)[0], spec=blocks)

    buffers = ldpc_encode_code_blocks(cut)
    coded = _join(select_bits(buffer, blocks, blocks.sendable_bits, 0) for buffer in buffers)  # all of it, in order
    code_blocks = cut.blocks[:, : blocks.info_bits].ravel()
    return _Protected(plan, buffers, {
        "crc_blocks": (bits, code_blocks, {
            "check_bits": code_blocks.size - transport.size, "code_blocks": blocks.n_blocks,
            "zeros_added": transport.size - bits.size,
        }),
        "ldpc_encode": (code_blocks, coded, {
            "base_graph": blocks.base_graph, "lifting_size": blocks.lifting_size,
            "repair_bits_available": coded.size - code_blocks.size + blocks.n_blocks * _never_sent(blocks),
        }),
    }), mcs_index


def _choose_bits(protected: _Protected, version: int) -> tuple[np.ndarray, dict]:
    """Rate matching and scrambling of one transmission. The repair bits fill the grid, so nothing is padded."""
    plan = protected.plan
    codeword = _join(
        interleave_bits(select_bits(buffer, plan.blocks, size, version), plan.modulation)
        for buffer, size in zip(protected.buffers, plan.sent_bits, strict=True)
    )
    payload = _frozen_array(scramble_bits(codeword, _SCRAMBLING_INIT), np.int8)
    return payload, {
        **protected.flow,
        "rate_match": (protected.flow["ldpc_encode"][1], codeword, {
            "redundancy_version": version, "bits_sent": codeword.size,
            "code_rate": plan.transport_bits / codeword.size,
        }),
        "scramble": (codeword, payload, {"bits_flipped": int(np.count_nonzero(payload != codeword))}),
    }


def _never_sent(blocks: CodeBlocks) -> int:
    return PUNCTURED_COLUMNS * blocks.lifting_size


def _repair(
    llrs: np.ndarray, sent: np.ndarray, plan: _Plan, version: int, kept: list[np.ndarray] | None,
) -> tuple[np.ndarray, bool, list[np.ndarray], dict]:
    """The receiver's side: (transport block bits, accepted, soft bits to keep, stage data).

    ``sent`` serves only to count errors. ``kept`` is what the earlier transmissions left, one array per code block, or None for the first.
    """
    blocks = plan.blocks
    codeword = descramble_llrs(llrs, _SCRAMBLING_INIT)
    pieces = np.split(codeword, np.cumsum(plan.sent_bits)[:-1])
    soft = [recover_soft_bits(deinterleave_llrs(piece, plan.modulation), blocks, version) for piece in pieces]
    if kept is not None:
        soft = [new + old for new, old in zip(soft, kept, strict=True)]
    graph = base_graph_array(blocks.base_graph, blocks.lifting_size)
    results = [decode_ldpc(decoder_input(block, blocks), graph, blocks.lifting_size) for block in soft]
    decoded = np.array([result.bits[: blocks.info_bits + blocks.filler_bits] for result in results], dtype=np.int8)
    joined = rejoin_code_blocks(decoded, blocks)
    checked = check_tb_crc(joined.bits)
    accepted = checked.valid and joined.all_cb_crcs_valid
    if not joined.bits.any():  # any CRC accepts all zeros, which is also what the decoder says when it learned nothing
        accepted = accepted and all(result.success for result in results)  # every bit was decided
    coded, decoded_blocks = _join(soft), decoded[:, : blocks.info_bits].ravel()
    return checked.payload, accepted, soft, {
        "undo_matching": (llrs, coded, {
            "never_received": int(np.count_nonzero(coded == 0.0)) + blocks.n_blocks * _never_sent(blocks),
            "wrong_bits_before_repair": int(np.count_nonzero((llrs < 0.0) != sent)),
        }),
        "ldpc_decode": (coded, decoded_blocks, {
            "passes": max(result.iterations for result in results),
            "failed_checks_before": sum(result.failed_checks[0] for result in results),
            "failed_checks_after": sum(result.failed_checks[-1] for result in results),
        }),
        "crc_check": (decoded_blocks, checked.payload, {
            "accepted": int(accepted),
            "code_blocks_passed": sum(joined.cb_crc_valid) if blocks.n_blocks > 1 else int(accepted),
        }),
    }


def run_signal_journey(message: str | np.ndarray, settings: JourneySettings | None = None) -> JourneyRun:
    """Send ``message`` through the link, again if asked, and keep the data on both sides of every stage used.

    Padding, pilots, the channel, the noise, the control message and the answer each have their own random stream from
    ``settings.seed``, so changing one setting does not reshuffle the others. The channel realization is the same whenever profile, delay spread, speed and
    carrier are, and a later transmission meets the same channel ``RETRANSMISSION_SLOTS`` slots further on: standing still,
    it meets the same fade. The first transmission does not depend on ``max_transmissions``.
    """
    settings = JourneySettings() if settings is None else settings
    _require(isinstance(settings, JourneySettings), "settings must be a JourneySettings")
    bits = message_to_bits(message)
    sent = message if isinstance(message, str) else _frozen_array(message, np.uint8)
    streams = np.random.SeedSequence(settings.seed).spawn(6)
    pad_rng, pilot_rng, channel_rng, noise_rng, control_rng, answer_rng = map(np.random.default_rng, streams)
    channel = None
    if settings.tdl_profile is not None:
        pdp = tdl_power_delay_profile(settings.tdl_profile, settings.delay_spread_s)
        doppler = max_doppler_hz(settings.speed_m_s, settings.carrier_hz)
        channel = pdp, doppler, draw_tdl_realization(channel_rng, pdp, doppler, n_realizations=1)

    if settings.code_rate is None:
        q = settings.modulation.bits_per_symbol
        config = _smallest_config(bits.size, settings.modulation, settings.mu, uplink=settings.uplink,
                                  spreading=settings.dft_spreading)
        padding = pad_rng.integers(0, 2, config.n_data_elements * q - bits.size, dtype=np.int8)
        payload = _frozen_array(np.concatenate((bits, padding)), np.int8)
        start = {"source_bits": (sent, bits, {"message_bits": bits.size, "padding_bits": padding.size})}
        over = _cross(settings, config, settings.modulation, payload, channel, 0.0, pilot_rng, noise_rng)
        decided = qam_hard_demap(over.symbols, settings.modulation)
        end = {"demap": (over.symbols, decided, {
            "wrong_bits_with_padding": int(np.count_nonzero(decided != payload)),
        })}
        return _record(settings, config, bits, sent, {**start, **over.flow, **end}, decided[: bits.size])

    protected, mcs_index = _protect(bits, settings)
    plan = protected.plan
    slot_s = plan.config.n_samples / plan.config.sample_rate_hz  # the grid lasts one slot
    start = {"source_bits": (sent, bits, {"message_bits": bits.size})}
    kept, runs, heard = None, (), 0
    for index in range(settings.max_transmissions):
        # A request moves on to the next bits. Hearing nothing back, as when control was lost, makes the same bits due again.
        version = DEFAULT_RV_SEQUENCE[heard]
        start_s = index * RETRANSMISSION_SLOTS * slot_s
        control, known, sent_version, known_version = None, plan, version, version
        if settings.control is not None:
            form = DciFormat0_0 if settings.uplink else DciFormat1_0
            grant = form(rb_start=0, n_rbs=plan.config.n_rb, mcs_index=mcs_index, redundancy_version=version)
            control = _send_control(grant, settings, channel, start_s - slot_s, control_rng)
            read = control.received
            if settings.uplink and read is None:  # without a grant the phone sends nothing
                coding = JourneyCoding(plan.blocks, plan.transport_bits, (), False, index + 1, version)
                runs += (_record(settings, plan.config, bits, sent, start, None, coding, runs, control),)
                continue
            if settings.uplink:
                sent_version = read.redundancy_version  # the phone follows its grant, the base station knows it already
            elif read is not None:
                known = _scheduled_plan(read.n_rbs, read.mcs_index, settings)
                known_version = read.redundancy_version
        payload, chosen = _choose_bits(protected, sent_version)
        over = _cross(settings, plan.config, plan.modulation, payload, channel, start_s, pilot_rng, noise_rng)
        flow, accepted, message_bits = {**start, **chosen, **over.flow}, False, None
        if control is not None and control.lost:
            flow = {name: data for name, data in flow.items() if STAGE_BY_ID[name].side != "receiver"}
        else:
            llrs = qam_soft_demap(over.symbols, known.modulation, over.noise)
            transport, accepted, kept, repaired = _repair(llrs, payload, known, known_version, kept)
            message_bits = transport[: bits.size]
            wrong = repaired["undo_matching"][2]["wrong_bits_before_repair"]
            flow |= {"demap": (over.symbols, llrs, {"wrong_bits_before_repair": wrong}), **repaired}
        read_it, done, answer = message_bits is not None, accepted, None
        if settings.answer is not None:
            # A phone that already has the message says so again, whatever became of the extra copy.
            given = accepted or any(run.coding.accepted for run in runs) if read_it else None
            answer = _send_answer(given, settings, channel, index * RETRANSMISSION_SLOTS + ANSWER_SLOTS, slot_s, answer_rng)
            read_it, done = answer.heard.ack is False, answer.heard.ack is True
        heard += read_it
        coding = JourneyCoding(plan.blocks, plan.transport_bits, plan.sent_bits, accepted, index + 1, sent_version)
        runs += (_record(settings, plan.config, bits, sent, flow, message_bits, coding, runs, control, answer),)
        if done:
            break
    return runs[-1]


def _send_control(grant: DciFormat1_0 | DciFormat0_0, settings: JourneySettings, channel, start_time_s: float, rng) -> JourneyControl:
    """Send ``grant`` to the phone over the same channel and noise level as the data, and read it back."""
    bandwidth = _MOST_RESOURCE_BLOCKS
    encode, decode = (encode_dci_0_0, decode_dci_0_0) if settings.uplink else (encode_dci_1_0, decode_dci_1_0)
    settings = replace(settings, uplink=False, dft_spreading=False)  # control goes down, whichever way the data goes
    coded, _ = encode(grant, bandwidth, CONTROL_BITS, c_rnti=_USER, n_id=_CELL)
    if settings.control == "withheld":
        heard = decode(None, bandwidth, c_rnti=_USER, n_id=_CELL)
        return JourneyControl(grant, heard.dci, _payload_bits(heard), None, None, None)
    config = _smallest_config(CONTROL_BITS, Modulation.QPSK, settings.mu)
    spare = rng.integers(0, 2, config.n_data_elements * 2 - CONTROL_BITS, dtype=np.int8)
    payload = _frozen_array(np.concatenate((coded, spare)), np.int8)
    over = _cross(settings, config, Modulation.QPSK, payload, channel, start_time_s, rng, rng)
    llrs = _frozen_array(qam_soft_demap(over.symbols, Modulation.QPSK, over.noise)[:CONTROL_BITS], float)
    heard = decode(llrs, bandwidth, c_rnti=_USER, n_id=_CELL)
    equalized = _frozen_array(over.symbols[: CONTROL_BITS // 2], complex)
    received = heard.dci
    if received is not None and (received.rb_start, received.n_rbs, received.mcs_index) != (
        grant.rb_start, grant.n_rbs, grant.mcs_index
    ):
        received = None
    return JourneyControl(grant, received, _payload_bits(heard), coded, llrs, equalized)


def _send_answer(given: bool | None, settings: JourneySettings, channel, slot: int, slot_s: float, rng) -> JourneyAnswer:
    """Send the phone's answer over the same channel and noise level as the data, and let the base station listen."""
    config = _config(1, settings.mu)
    hops = tuple(pucch_n_cs(_CELL, slot % (10 * 2**settings.mu), symbol) for symbol in ANSWER_SYMBOLS)
    place = {"group_u": _CELL % NUM_SEQUENCE_GROUPS, "n_cs": hops}
    elements = np.zeros((config.n_subcarriers, config.pilot_mask.shape[1]), complex)
    on_air = None
    if given is not None and settings.answer == "sent":
        on_air = encode_pucch_format0_harq_ack(given, n_symbols=len(ANSWER_SYMBOLS), **place)
        elements[:, ANSWER_SYMBOLS] = on_air
    if channel is None:
        faded = ofdm_modulate(elements, config)
    else:
        faded = transmit_through_tdl(elements, config, channel[2], start_time_s=slot * slot_s)[0]
    grid = ofdm_demodulate(add_awgn(rng, faded, settings.es_n0_db), config)
    at_receiver = _frozen_array(grid[:, ANSWER_SYMBOLS], complex)
    heard = detect_pucch_format0_harq_ack(at_receiver, noise_var=10.0 ** (-settings.es_n0_db / 10.0), **place)
    return JourneyAnswer(given, heard, on_air, at_receiver)


def _payload_bits(heard: Dci1_0DecodeResult) -> int:
    return heard.polar_result.spec.k_bits - 24  # without the CRC


@dataclass(frozen=True, eq=False)
class _Crossing:
    """What the receiver holds after one trip over the air, and the record of the trip."""

    symbols: np.ndarray  # ready to be read as bits
    noise: np.ndarray  # expected noise power of each
    flow: Mapping[str, tuple[Any, Any, dict[str, float | int]]]


def _cross(
    settings, config: OfdmConfig, modulation: Modulation, payload: np.ndarray, channel, start_time_s: float,
    pilot_rng, noise_rng,
) -> _Crossing:
    """Modulate ``payload``, send it over ``channel`` (None for noise alone) and equalize what arrives."""
    symbols = qam_map(payload, modulation)
    grid = resource_grid_from_bits(pilot_rng, config, payload, modulation)
    on_grid = symbols
    if settings.dft_spreading:
        on_grid = transform_precode(symbols, config.n_rb)  # one transform for each OFDM symbol that carries data
        elements = grid.elements.copy()
        elements.T[~config.pilot_mask.T] = on_grid
        grid = replace(grid, elements=elements)
    waveform = ofdm_modulate(grid.elements, config)
    if channel is None:
        faded, channel_facts = waveform, {"paths": 1, "rms_delay_spread_ns": 0.0, "max_doppler_hz": 0.0}
    else:
        pdp, doppler, realization = channel
        faded = transmit_through_tdl(grid.elements, config, realization, start_time_s=start_time_s)[0]
        channel_facts = {
            "paths": pdp.n_taps,
            "rms_delay_spread_ns": pdp.rms_delay_spread_s * 1e9,
            "longest_delay_ns": max(pdp.delays_s) * 1e9,
            "cyclic_prefix_ns": config.shortest_cp_s * 1e9,
            "max_doppler_hz": doppler,
        }
    if start_time_s:
        channel_facts["sent_after_ms"] = start_time_s * 1e3
    noisy = add_awgn(noise_rng, faded, settings.es_n0_db)
    received_grid = ofdm_demodulate(noisy, config)
    estimate = ls_channel_estimate(received_grid[None], grid)
    equalized = data_elements(equalize(received_grid[None], estimate)[0], config)
    # Dividing by the channel divides the noise too, so a faded element is trusted less.
    noise = 10.0 ** (-settings.es_n0_db / 10.0) / np.abs(data_elements(estimate[0], config)) ** 2
    ready, spread, despread, peaks = equalized, {}, {}, {}
    if settings.uplink:
        peaks["data_peak_to_average_db"] = _data_peak_to_average_db(grid.elements, config)
    if settings.dft_spreading:
        ready, noise = _undo_spreading(equalized, noise, config)
        spread["spread"] = (symbols, on_grid, {"tones_per_symbol": config.n_subcarriers})
        despread["despread"] = (equalized, ready, {"evm_percent": 100.0 * evm_rms(ready, symbols)})
    return _Crossing(ready, noise, {
        "qam_map": (payload, symbols, {"bits_per_symbol": modulation.bits_per_symbol, "symbols": symbols.size}),
        **spread,
        "resource_grid": (on_grid, grid.elements, {
            "resource_blocks": config.n_rb,
            "bandwidth_khz": config.occupied_bandwidth_hz / 1e3,
            "pilot_share": 1.0 - config.n_data_elements / grid.elements.size,
        }),
        "ofdm_modulate": (grid.elements, waveform, {
            "samples": config.n_samples,
            "duration_us": config.n_samples / config.sample_rate_hz * 1e6,
            "peak_to_average_db": _peak_to_average_db(waveform),  # high for repetitive bits that are not scrambled
            **peaks,
        }),
        "fading": (waveform, faded, channel_facts),
        "noise": (faded, noisy, {"es_n0_db": settings.es_n0_db}),
        "ofdm_demodulate": (noisy, received_grid, {"fft_size": config.n_fft}),
        "equalize": (received_grid, equalized, {"evm_percent": 100.0 * evm_rms(equalized, on_grid)}),
        **despread,
    })


def _undo_spreading(equalized: np.ndarray, noise: np.ndarray, config: OfdmConfig) -> tuple[np.ndarray, np.ndarray]:
    """(symbols, expected noise power of each), weighing each subcarrier by its strength first (MMSE).

    The inverse transform mixes every subcarrier into every symbol, so without the weights one deep fade would spoil all.
    The weights shrink the symbols by their mean, which is divided out again.
    """
    weight = 1.0 / (1.0 + noise)
    mean = weight.reshape(-1, config.n_subcarriers).mean(axis=1).repeat(config.n_subcarriers)
    return inverse_transform_precode(weight * equalized, config.n_rb) / mean, (1.0 - mean) / mean


def _data_peak_to_average_db(elements: np.ndarray, config: OfdmConfig) -> float:
    """Median over the OFDM symbols that carry data, sampled up to 4 times as finely to catch peaks between samples.

    The pilots are left out: here they are random, while a real phone sends pilots chosen for their low peaks.
    """
    finer = min(4, FFT_SIZES[-1] // config.n_fft)
    peaks = measure_waveform_papr(elements, config, oversampling=finer).per_symbol_papr_db
    return float(np.median(np.delete(peaks, config.pilot_symbols)))


def _record(settings, config, bits, sent, flow, message_bits, coding=None, earlier=(), control=None, answer=None) -> JourneyRun:
    """Add the last stage, unless nothing was read, and freeze everything.

    A stage that is not used passes the bits on unchanged, so each stage starts where the last one used ended.
    """
    if message_bits is not None:
        received = bits_to_message(message_bits, None if isinstance(sent, str) else sent.shape)
        errors = int(np.count_nonzero(message_bits != bits))
        flow = {**flow, "message": (message_bits, received, {"wrong_bits": errors, "bit_error_rate": errors / bits.size})}
    return JourneyRun(
        settings=settings,
        config=config,
        n_message_bits=bits.size,
        stages=MappingProxyType({
            name: StageData(_read_only(before), _read_only(after), MappingProxyType(facts))
            for name, (before, after, facts) in flow.items()
        }),
        coding=coding,
        earlier=earlier,
        control=control,
        answer=answer,
    )


def _peak_to_average_db(waveform: np.ndarray) -> float:
    power = np.abs(waveform) ** 2
    return 10.0 * math.log10(float(power.max() / power.mean()))


def _read_only(value: Any) -> Any:
    if isinstance(value, np.ndarray) and value.flags.writeable:
        return _frozen_array(value, value.dtype)
    return value


def trace_bit(run: JourneyRun, bit_index: int) -> BitTrace:
    """Follow message bit ``bit_index`` from the source to the receiver's decision."""
    _require(isinstance(run, JourneyRun), "run must be a JourneyRun")
    index = _positive_int(bit_index, "bit_index", 0)
    _require(index < run.n_message_bits, f"bit_index must be below {run.n_message_bits}")
    config = run.config
    q = run.settings.modulation.bits_per_symbol
    positions = _bit_positions(run, index)
    if not run.transmitted:
        return BitTrace(index, int(run.stages["source_bits"].after[index]), False, *[None] * 9, MappingProxyType(positions))
    place = positions["scrambled bits"]
    on_air = place is not None
    if not on_air:  # show the start of its code block
        place = sum(run.coding.sent_bits[: _code_block(run, index)[0]])
    symbol, position = divmod(place, q)
    # Data elements run through the subcarriers first, then the OFDM symbols, skipping pilots.
    ofdm_symbol, subcarrier = (int(axis[symbol]) for axis in np.nonzero(~config.pilot_mask.T))
    first = int(config.symbol_starts[ofdm_symbol])
    return BitTrace(
        bit_index=index,
        sent=int(run.stages["source_bits"].after[index]),
        on_air=on_air,
        symbol_index=symbol,
        bit_in_symbol=position,
        subcarrier=None if run.settings.dft_spreading else subcarrier,
        ofdm_symbol=ofdm_symbol,
        first_sample=first,
        end_sample=first + int(config.cp_lengths[ofdm_symbol]) + config.n_fft,
        sent_symbol=complex(run.stages["qam_map"].after[symbol]),
        equalized_symbol=complex(run.stages["demap"].before[symbol]) if "demap" in run.stages else None,
        received=int(run.stages["message"].before[index]) if "message" in run.stages else None,
        positions=MappingProxyType(positions),
    )


def _code_block(run: JourneyRun, index: int) -> tuple[int, int]:
    """(code block, place in it) of a message bit."""
    blocks = run.coding.blocks
    return divmod(index, (run.coding.transport_bits + _transport_crc_bits(run)) // blocks.n_blocks)


def _transport_crc_bits(run: JourneyRun) -> int:
    check_bits = run.stages["crc_blocks"].facts["check_bits"]
    return check_bits - 24 * run.coding.blocks.n_blocks if run.coding.blocks.n_blocks > 1 else check_bits


def _bit_positions(run: JourneyRun, index: int) -> dict[str, int | None]:
    if run.coding is None:
        return dict.fromkeys(("message bits", "scrambled bits", "received bits", "decoded bits"), index)
    if not run.transmitted:
        flows = ("code blocks", "coded bits", "codeword", "scrambled bits", "received bits", "received coded bits",
                 "decoded blocks", "decoded bits")
        return {"message bits": index, **dict.fromkeys(flows)}
    blocks, sizes = run.coding.blocks, run.coding.sent_bits
    block, place = _code_block(run, index)
    buffered = place - _never_sent(blocks)
    coded = on_air = None
    if buffered >= 0:
        coded = block * blocks.sendable_bits + buffered
        turn = np.flatnonzero(rate_match_order(blocks, sizes[block], run.coding.redundancy_version) == buffered)
        if turn.size:
            # Written by rows of one bit per symbol position, read by columns (TS 38.212 section 5.4.2.2).
            q = run.settings.modulation.bits_per_symbol
            row, column = divmod(int(turn[0]), sizes[block] // q)
            on_air = sum(sizes[:block]) + column * q + row
    in_block = block * blocks.info_bits + place
    if "message" not in run.stages:  # the control message was lost: nothing was decoded
        return {
            "message bits": index, "code blocks": in_block, "coded bits": coded, "codeword": on_air,
            "scrambled bits": on_air, "received bits": None, "received coded bits": None,
            "decoded blocks": None, "decoded bits": None,
        }
    return {
        "message bits": index, "code blocks": in_block, "coded bits": coded, "codeword": on_air,
        "scrambled bits": on_air, "received bits": on_air, "received coded bits": coded,
        "decoded blocks": in_block, "decoded bits": index,
    }
