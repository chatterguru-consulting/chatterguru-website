"""Signal Journey stage texts at three levels of detail (leadership, STEM, SME) for the guided 3GPP link (#2326).

Texts only: which stages exist, their order and which belong to error repair is in ``signal_journey.STAGES``.
``CONTROL_TEXT``, ``CONTROL_LOST_TEXT``, ``SEND_AGAIN_TEXT``, ``UPLINK_TEXT``, ``GRANT_TEXT``,
``GRANT_LOST_TEXT``, ``ANSWER_TEXT`` and ``ANSWER_LOST_TEXT`` explain what is not a stage of its own.
``SPREADING_TEXTS`` holds the two stages that only ``signal_journey.UPLINK_STAGES`` has. The
leadership fields use no acronym, say what the stage does before comparing it with anything, and say where the
comparison stops being true. The level is how much detail someone wants or needs, not how able they are.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class StageText:
    """What one stage says. ``leadership`` states what the stage does before any comparison is offered."""

    leadership: str
    analogy: str
    analogy_limit: str  # where the comparison stops being true
    trade_off: str
    stem: str
    sme: str


STAGE_TEXTS: Mapping[str, StageText] = MappingProxyType({
    "source_bits": StageText(
        leadership="Turns the message into one long list of ones and zeros, the only thing the rest of the link handles.",
        analogy="Like spelling a sentence in Morse code before sending it.",
        analogy_limit="Morse gives common letters shorter codes. Here every byte takes eight bits.",
        trade_off="A richer message, such as a picture, needs more bits and so more time or spectrum.",
        stem="Text becomes UTF-8 bytes and a picture becomes one byte per pixel. Each byte is written as eight bits, "
        "most significant first.",
        sme="Raw payload bits without a header; the receiver is told their number. Without error repair, random padding "
        "fills the grid. With it, the bits become a transport block, with zeros added only to give equal code blocks.",
    ),
    "crc_blocks": StageText(
        leadership="Adds a short check value, so the receiver can tell whether the message arrived intact, and divides "
        "long messages into blocks.",
        analogy="Like writing the number of pages on a cover sheet, so the reader knows if one is missing.",
        analogy_limit="A page count misses a changed word. This check catches almost any change, but cannot fix it.",
        trade_off="A few extra bits buy confidence that a message accepted is a message received correctly.",
        stem="The check bits are the remainder of a polynomial division over all the message bits. Flip any single bit "
        "and the remainder no longer matches.",
        sme="Transport block CRC of 24 bits above 3824 bits and 16 bits otherwise, then segmentation with a 24-bit CRC "
        "per code block when there is more than one (TS 38.212 7.2.1 to 7.2.3).",
    ),
    "ldpc_encode": StageText(
        leadership="Adds extra bits, worked out from the message, that let the receiver repair damage without asking "
        "for the message again.",
        analogy="Like a crossword, where each letter is confirmed by two words, so a smudged one can be worked out.",
        analogy_limit="A crossword needs a reader who knows the language. Here the repair follows fixed arithmetic.",
        trade_off="More protection reaches farther and survives more noise, but leaves less room for the message.",
        stem="Each added bit is a parity check on a chosen few others. The code rate is message bits divided by all "
        "bits sent: at rate one half, half of what is sent is protection.",
        sme="LDPC with base graph 1 or 2, chosen from block size and code rate, then a lifting size and filler bits "
        "(TS 38.212 5.3.2, 7.2.2 and 7.2.4).",
    ),
    "rate_match": StageText(
        leadership="Picks how many protected bits to send now, and spreads neighbouring bits apart so that one burst "
        "of interference cannot destroy a whole section.",
        analogy="Like posting the pages of a report in several envelopes, so one lost envelope never costs a chapter.",
        analogy_limit="Envelopes are lost whole. On the air the damage is usually partial and uneven.",
        trade_off="Sending fewer protected bits is faster. The ones held back can be sent later if they are needed.",
        stem="Coded bits are read from a circular buffer until the space available is full, then written into a table "
        "by rows and read out by columns. A run of errors in the air becomes scattered single errors.",
        sme="Bit selection from the circular buffer by redundancy version, then the row-column interleaver with one row "
        "per bit of the modulation symbol (TS 38.212 5.4.2.1 and 5.4.2.2).",
    ),
    "scramble": StageText(
        leadership="Flips some of the bits in a pattern both ends know, so the signal has no telltale repetition and "
        "nearby base stations interfere with each other as if they were plain noise.",
        analogy="Like two choirs in adjoining rooms singing different songs, so neither is mistaken for the other.",
        analogy_limit="It keeps nothing secret. The pattern is published, and encryption happens elsewhere.",
        trade_off="It costs almost nothing, and makes the interference from other cells easier to live with.",
        stem="Each bit is combined by exclusive-or with a pseudorandom sequence. Doing the same again at the receiver "
        "restores the original bits.",
        sme="Length-31 Gold sequence seeded from the RNTI and a cell or configured identity (TS 38.211 5.2.1 and "
        "7.3.1.1).",
    ),
    "qam_map": StageText(
        leadership="Groups the bits and gives each group its own signal strength and timing, which is what a radio can "
        "actually send.",
        analogy="Like choosing how fast to talk: quickly in a quiet room, slowly in a noisy one.",
        analogy_limit="A listener can guess a missed word from the sentence. Here each symbol is first read alone.",
        trade_off="Packing more bits into each symbol is faster, but needs a stronger, cleaner signal.",
        stem="Each group of 2, 4, 6 or 8 bits selects one point on a grid of amplitudes and phases. Denser grids put "
        "the points closer together, so less noise is needed to confuse two of them.",
        sme="Gray-mapped QPSK, 16QAM, 64QAM or 256QAM with unit mean power (TS 38.211 5.1.3 to 5.1.6).",
    ),
    "resource_grid": StageText(
        leadership="Gives every symbol its own small slot of time and frequency, and reserves some slots for known "
        "marks that show the receiver what the air is doing.",
        analogy="Like a train timetable with a few test trains that carry no passengers but reveal the track's "
        "condition.",
        analogy_limit="Trains take turns on a track. Here hundreds of slots are used at the same moment.",
        trade_off="More known marks track a changing channel better, but take slots away from the message.",
        stem="Rows are narrow frequencies and columns are short moments. The known symbols, called pilots, sit on every "
        "second row of two columns.",
        sme="One 14-symbol slot. The pilots are laid out like a type-1 DM-RS on symbols 2 and 11, but carry random QPSK "
        "instead of the standard's sequence (TS 38.211 7.3.1.6 and 7.4.1.1).",
    ),
    "ofdm_modulate": StageText(
        leadership="Sends everything on many slow, side-by-side tones instead of one fast stream, and leaves a short "
        "guard before each step so that echoes die away first.",
        analogy="Like pausing between words in an echoing hall, so each one is heard clearly.",
        analogy_limit="The guard is not silence. It repeats the end of the coming step, which keeps the tones separate.",
        trade_off="A longer guard survives longer echoes, but spends time that could carry the message.",
        stem="An inverse Fourier transform adds up all the tones of one column of the grid. The last part of the result "
        "is copied to the front as the guard, called the cyclic prefix.",
        sme="CP-OFDM with the normal cyclic prefix and a unitary inverse FFT; no windowing, filter or amplifier "
        "(TS 38.211 5.3.1).",
    ),
    "fading": StageText(
        leadership="Buildings and movement send the signal along many paths at once. The copies add up in some places "
        "and cancel in others.",
        analogy="Like ripples from several stones in a pond, high where they meet in step and flat where they do not.",
        analogy_limit="These paths are drawn from published statistics. They are not a map of any real street.",
        trade_off="Nobody chooses the signal's path. The choices are how much protection and spectrum to spend against it.",
        stem="Each path has a delay and a strength that changes with movement. Different delays make some frequencies "
        "fade while others stay strong.",
        sme="One tapped-delay-line realization, TDL-A to TDL-E, scaled to the chosen delay spread, with Jakes Doppler "
        "(TR 38.901 7.7.2 and 7.7.3). Path loss is not applied.",
    ),
    "noise": StageText(
        leadership="Every receiver adds a faint random hiss of its own. What matters is how far the signal stands above "
        "it.",
        analogy="Like background chatter at dinner: a raised voice or a shorter distance makes the words clear again.",
        analogy_limit="Chatter has words that can distract. This hiss is pure chance and carries nothing.",
        trade_off="A stronger signal costs power or needs a closer mast. A weaker one costs speed.",
        stem="Independent Gaussian noise is added to every sample. The setting is the energy per symbol divided by the "
        "noise density, in decibels: 10 dB more means ten times less noise.",
        sme="Complex white Gaussian noise at the chosen Es/N0 per resource element, for a channel of unit mean power. "
        "The cyclic prefix's energy is not counted.",
    ),
    "ofdm_demodulate": StageText(
        leadership="Drops the guard and separates the side-by-side tones again, giving back the timetable as it "
        "arrived.",
        analogy="Like hearing a chord and naming each of its notes.",
        analogy_limit="A musician may miss a quiet note. This separation is exact while echoes fit inside the guard.",
        trade_off="It is quick to compute. If echoes outlast the guard, extra signal strength does not help.",
        stem="A Fourier transform over each step, after skipping its cyclic prefix, returns one value per slot of the "
        "grid.",
        sme="Unitary FFT with ideal timing on the zero-delay path. Delays beyond the prefix cause inter-symbol and "
        "inter-carrier interference.",
    ),
    "equalize": StageText(
        leadership="Compares the known marks with how they arrived, works out what the air did to them, and undoes it "
        "for the whole message.",
        analogy="Like correcting the color of a photo from a white card placed in the scene.",
        analogy_limit="A card shows one lighting. Here the correction differs for every slot and is estimated between "
        "marks.",
        trade_off="Where the signal faded badly, turning it back up turns the noise up as well.",
        stem="Dividing each received pilot by its known value gives the channel there, and interpolation fills the "
        "gaps. Every other slot is then divided by the estimate, which regroups the smeared points.",
        sme="Least-squares estimate on the pilots, linear interpolation in frequency and time, one-tap zero forcing. "
        "EVM compares the result with the symbols sent.",
    ),
    "demap": StageText(
        leadership="Decides which symbol each received value was most likely meant to be, and reads its bits back.",
        analogy="Like reading untidy handwriting by picking the letter that looks closest.",
        analogy_limit="A reader uses the rest of the word. This step judges each symbol alone.",
        trade_off="A firm yes or no is simple. Keeping a measure of doubt helps the repair step that follows.",
        stem="Each point goes to its nearest neighbour on the original grid. Noise that pushes a point over a boundary "
        "usually costs one wrong bit. With error repair, each bit also carries a number saying how sure the choice is.",
        sme="Without error repair, hard decisions per axis. With it, max-log likelihood ratios "
        "(nr_soft_receiver.qam_soft_demap) with noise N0/|H|^2 per element, so faded elements count less.",
    ),
    "undo_matching": StageText(
        leadership="Reverses the known flips and the reordering, so every protected bit is back where the repair step "
        "expects it.",
        analogy="Like opening the envelopes and putting the pages back in order.",
        analogy_limit="Missing pages are not blank here. They are marked as unknown, which the repair step can use.",
        trade_off="It costs only memory, and turns one burst of damage into scattered gaps that are easier to repair.",
        stem="The same pseudorandom sequence and the inverse table lookup are applied. Bits that were never sent enter "
        "the decoder with no confidence either way.",
        sme="Descrambling, deinterleaving, then adding repeats and any earlier transmissions in the circular buffer "
        "(TS 38.212 5.4.2, TS 38.211 7.3.1.1).",
    ),
    "ldpc_decode": StageText(
        leadership="Uses the extra bits to find and repair errors, going over the message several times until "
        "everything agrees.",
        analogy="Like solving a sudoku, where each cell you settle helps to settle others.",
        analogy_limit="A sudoku has one certain answer. With too much damage, this can fail or stop at a wrong one.",
        trade_off="More rounds repair more damage, but take time and battery.",
        stem="Bits and parity checks exchange confidence values. After each pass more checks are satisfied, until all "
        "are or the limit is reached.",
        sme="Layered normalized min-sum on the lifted base graph, at most 25 passes. The standard defines the code, not "
        "the decoder (TS 38.212 5.3.2).",
    ),
    "crc_check": StageText(
        leadership="Works out the check value again. If it matches, the message is accepted. If not, the "
        "receiver asks for different repair bits, as often as this run allows.",
        analogy="Like counting the pages against the cover sheet and calling the sender if the number is wrong.",
        analogy_limit="The sender does not simply repeat the same pages, but can send different repair bits.",
        trade_off="Asking again costs a short delay. Accepting a damaged message would cost far more.",
        stem="The remainder is recomputed over the decoded bits. A mismatch can trigger another transmission, "
        "which is combined with what already arrived.",
        sme="Code block and transport block CRC, then HARQ with redundancy versions 0, 2, 3, 1. The feedback is "
        "error-free unless the phone's answer is sent too, and all code blocks are sent again (TS 38.212 5.1 and 5.4.2.1).",
    ),
    "message": StageText(
        leadership="Turns the bits back into words or a picture, and shows what the journey changed.",
        analogy="Like reading the telegram at the other end.",
        analogy_limit="A clerk might correct a misspelling. Here whatever arrived is shown as it is.",
        trade_off="Every choice along the way shows up here, as a message that is right, damaged or late.",
        stem="Bits are regrouped into bytes. One wrong bit changes one pixel or, in text, usually one character.",
        sme="Payload bits without the padding, shown even when the check failed. Bytes that are not valid UTF-8 are shown as U+FFFD.",
    ),
})

CONTROL_TEXT = StageText(
    leadership="Tells the receiver where its message is and how to read it. This short note goes ahead of the message, "
    "with its own strong protection.",
    analogy="Like the delivery note that says which parcel is yours and how to open it.",
    analogy_limit="A parcel without a note can still be opened. Here the message cannot be read without it.",
    trade_off="The note uses time and spectrum that could carry messages, but without it nothing can be read.",
    stem="It is a few dozen bits, sent with many repair bits and two bits per symbol. It names the share of the "
    "spectrum, how densely the bits are packed, the code rate and which repair bits were sent.",
    sme="DCI format 1_0 with a CRC masked by the C-RNTI and a polar code, in QPSK at aggregation level 4 (TS 38.212 7.3, "
    "TS 38.211 7.3.2). It has its own slot just before the data, and the receiver knows where to look: no blind search.",
)

CONTROL_LOST_TEXT = StageText(
    leadership="The note that explains how to read the message did not arrive. The message itself may be strong, but the "
    "receiver cannot read it, so it reports nothing instead of guessing.",
    analogy="Like a letter in a language nobody told you about.",
    analogy_limit="A person might guess the language. This receiver does not try.",
    trade_off="Stronger protection for the note makes this rarer, but leaves less room for messages.",
    stem="The check on the control message failed, so the receiver does not know the allocation, modulation or code rate. "
    "The data is not decoded.",
    sme="No PDSCH decoding without a valid DCI. The transmitter gets no answer and sends the same redundancy version "
    "again, if this run allows another transmission.",
)

SEND_AGAIN_TEXT = StageText(
    leadership="When the check fails, the sender sends different repair bits. The receiver adds them to what it already "
    "has, so a damaged first try still helps.",
    analogy="Like asking someone to say it again in other words, and putting both answers together.",
    analogy_limit="A listener judges by meaning. Here the receiver adds up how sure it is of each bit.",
    trade_off="Each new try costs time and spectrum. In return, the first try can carry more message and less protection.",
    stem="Confidence values for the same bit are added, and new repair bits lower the overall code rate. If the "
    "receiver stands still, every try meets the same echoes, so a deep fade can last.",
    sme="HARQ with incremental redundancy, versions 0, 2, 3, 1, combined in the circular buffer. Tries are 8 slots apart, "
    "feedback is error-free unless the phone's answer is sent too, and all code blocks are sent again (TS 38.212 5.4.2.1).",
)

UPLINK_TEXT = StageText(
    leadership="The phone sends and the base station receives. The steps are nearly the same, but a phone has a small "
    "battery and a small transmitter, so it must use its power carefully.",
    analogy="Like answering across a large hall without a microphone, while the speaker on stage has one.",
    analogy_limit="A person can simply shout. A phone has a fixed limit on how strongly it may send.",
    trade_off="A phone can use less spectrum to reach farther, but then its message takes longer.",
    stem="The base station decides when each phone may send and on which part of the spectrum. Without a "
    "control message, this lesson takes that permission as given. Noise is set by hand, so the phone's lower power is not calculated.",
    sme="UL-SCH on PUSCH (TS 38.212 6.2, TS 38.211 6.3.1), where the stage notes cite the downlink clauses. One layer; "
    "DM-RS fill symbols 2 and 11. Power control and timing advance are not modelled.",
)

SPREADING_TEXTS: Mapping[str, StageText] = MappingProxyType({
    "spread": StageText(
        leadership="Mixes each group of symbols over all the tones, so the signal has lower peaks. The phone's "
        "transmitter can then work closer to its full strength.",
        analogy="Like carrying shopping in two even bags instead of one heavy and one light.",
        analogy_limit="Bags stay apart. Here every tone carries a little of every symbol.",
        trade_off="Lower peaks help a phone at the edge of coverage. In return, only certain widths of spectrum fit, and "
        "weak tones affect every symbol.",
        stem="A Fourier transform is applied to the symbols of one time step before they are placed on the tones. The "
        "inverse transform that follows nearly undoes it, so the signal again looks like one symbol after another.",
        sme="Transform precoding (DFT-s-OFDM) with 12 times 2^a 3^b 5^c subcarriers (TS 38.211 6.3.1.4). Without pi/2-BPSK, "
        "low-peak pilot sequences or an amplifier model, so only the lower peaks of the data symbols are shown.",
    ),
    "despread": StageText(
        leadership="Gathers each symbol back from all the tones, trusting the strong tones more than the weak ones.",
        analogy="Like asking a whole room what was said, and listening most to those who sat close.",
        analogy_limit="People remember different things. Here every tone holds an exact share of each symbol.",
        trade_off="One weak tone no longer ruins a symbol by itself, but every symbol suffers a little from it.",
        stem="Each tone is weighted by its strength against the noise, and then the inverse transform is applied. All "
        "symbols of one time step end up equally reliable.",
        sme="Per-subcarrier MMSE weights, inverse DFT (TS 38.211 6.3.1.4) and removal of the bias. Residual noise is "
        "(1 - m)/m, with m the mean weight. Errors in the channel estimate are not included in the weights.",
    ),
})

GRANT_TEXT = StageText(
    leadership="A phone may not send whenever it likes. The base station first tells it when, where and how to send, so "
    "that phones do not talk over each other.",
    analogy="Like a chairperson who gives each speaker the floor.",
    analogy_limit="A speaker can talk without being asked. This phone waits for its permission.",
    trade_off="Asking and waiting costs time, but keeps the shared spectrum in order.",
    stem="The permission is a few dozen bits, sent from the base station to the phone with strong protection. It names the "
    "share of the spectrum, how densely to pack the bits, the code rate and which repair bits to send.",
    sme="DCI format 0_0 with a CRC masked by the C-RNTI, padded to the size of format 1_0 (TS 38.212 7.3.1.1.1). MCS from "
    "Table 5.1.3.1-1, or 6.1.4.1-1 with transform precoding (TS 38.214 6.1.4.1), so no 256QAM. It has its own slot just "
    "before the data. The phone's request to send is not modelled, nor are grants that last.",
)

GRANT_LOST_TEXT = StageText(
    leadership="The permission to send did not arrive, so the phone stays silent. Nothing is wrong with the message. It is "
    "still waiting on the phone.",
    analogy="Like a speaker who did not hear the chairperson call their name.",
    analogy_limit="People in the room would notice the pause. The base station only finds that nothing arrived.",
    trade_off="Stronger protection for the permission makes this rarer, but leaves less room for messages.",
    stem="The check on the control message failed, so the phone does not know when or how to send. No waveform exists, so "
    "there is nothing to show after the message bits.",
    sme="No PUSCH without a valid DCI. The base station grants the same redundancy version again, if this run allows "
    "another transmission. Finding out that nothing was sent is assumed to be free of error.",
)
ANSWER_TEXT = StageText(
    leadership="After each message the phone sends back a very short answer: received, or send it again. The base station "
    "acts on what it hears.",
    analogy="Like a radio operator who replies 'copy' or 'say again'.",
    analogy_limit="An operator can explain what was missed. This answer is only yes or no.",
    trade_off="Waiting for an answer costs time, but the base station sends again only when it needs to.",
    stem="The answer is one bit. It is sent as one of two patterns over 12 subcarriers, and the base station checks which "
    "pattern fits better. If neither stands out from the noise, it has heard nothing.",
    sme="HARQ-ACK on PUCCH format 0, two symbols, cyclic shift 0 or 6 (TS 38.211 6.3.2.3, TS 38.213 9.2.3). Non-coherent "
    "detection with a known noise level and a 1% false alarm target in silence. Same Es/N0 as the data, so the phone's lower "
    "power is not modelled.",
)
ANSWER_LOST_TEXT = StageText(
    leadership="The base station did not hear an answer. It cannot know whether the message arrived, so it sends the same "
    "thing again while tries are left.",
    analogy="Like posting a letter again because no reply came.",
    analogy_limit="A person might phone to ask. The base station only has this one short answer to go by.",
    trade_off="Sending again may be a waste if the phone already has the message. Giving up could lose it.",
    stem="Neither pattern stood out from the noise. Either the answer was lost, or the phone missed the control message and "
    "had nothing to answer. The base station cannot tell the two apart.",
    sme="DTX: both correlations stayed below the threshold. The same redundancy version is sent again. A phone that already "
    "decoded the block answers ACK again.",
)
