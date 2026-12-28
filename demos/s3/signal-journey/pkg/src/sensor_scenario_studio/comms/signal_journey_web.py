"""Signal Journey for the browser: plain settings in, a small JSON-safe lesson out (#2326, web lane L1 of #2394).

One bounded function, :func:`journey_lesson`, that a phone page can call through Pyodide. It runs
``signal_journey.run_signal_journey`` and shapes every try for drawing: bits, constellation points, a resource grid and
a waveform outline. Long signals are shortened for the screen, and the counts beside them are always of the whole signal.

Differs from ``signal_journey``: it derives nothing, it only calls that engine and reduces its arrays. Differs from
``workbench/qt_link_walkthrough``: that is the desktop screen; this has no user interface and imports no Qt.

Synthetic, unclassified, educational only (IP_BOUNDARY.md): simulated echoes and noise, no real network.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

import numpy as np

from sensor_scenario_studio.comms.signal_journey import (
    JourneyRun,
    JourneySettings,
    Stage,
    run_signal_journey,
)
from sensor_scenario_studio.comms.signal_journey_text import (
    CONTROL_LOST_TEXT,
    CONTROL_TEXT,
    GRANT_LOST_TEXT,
    GRANT_TEXT,
    SEND_AGAIN_TEXT,
    SPREADING_TEXTS,
    STAGE_TEXTS,
    UPLINK_TEXT,
    StageText,
)

RESULT_SCHEMA = "s3-signal-journey-v1"
MAX_TEXT_BYTES = 160
SHOWN_BITS = 192
SHOWN_POINTS = 400
WAVE_COLUMNS = 240
MODULATION_CHOICES = ("QPSK", "16QAM", "64QAM")  # the engine refuses 256QAM with a control message at CODE_RATE
CONTROL_CHOICES = ("assumed", "sent", "withheld")
SIGNAL_DB = (-5.0, 30.0)
MAX_TRIES = 4
MAX_SEED = 9999
CODE_RATE = 0.5  # at least one repair bit per message bit, as on the desktop screen

DEFAULTS: Mapping[str, Any] = {
    "text": "Meet at the lighthouse at noon.",
    "uplink": False,
    "repair": False,
    "signal_db": 15.0,
    "tries": 1,
    "modulation": "QPSK",
    "control": "assumed",
    "spreading": False,
    "seed": 2027,
}
# What the received bits of a stage should have been: the output of this earlier stage.
_SENT_AS = {"demap": "scramble", "undo_matching": "ldpc_encode", "ldpc_decode": "crc_blocks"}


def _checked(params: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(params) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(sorted(map(str, unknown)))}")
    p = {**DEFAULTS, **params}
    if not isinstance(p["text"], str) or not p["text"].strip():
        raise ValueError("Type a message first")
    try:
        size = len(p["text"].encode("utf-8"))
    except UnicodeEncodeError as exc:  # a lone surrogate
        raise ValueError("This message has a character that cannot be sent") from exc
    if size > MAX_TEXT_BYTES:
        raise ValueError(f"The message is too long: {size} of at most {MAX_TEXT_BYTES} bytes")
    for name in ("uplink", "repair", "spreading"):
        if not isinstance(p[name], bool):
            raise ValueError(f"{name} must be true or false")
    signal = p["signal_db"]
    if isinstance(signal, bool) or not isinstance(signal, (int, float)) or not SIGNAL_DB[0] <= signal <= SIGNAL_DB[1]:
        raise ValueError(f"signal_db must be a number from {SIGNAL_DB[0]:g} to {SIGNAL_DB[1]:g}")
    for name, low, high in (("tries", 1, MAX_TRIES), ("seed", 0, MAX_SEED)):
        if isinstance(p[name], bool) or not isinstance(p[name], int) or not low <= p[name] <= high:
            raise ValueError(f"{name} must be a whole number from {low} to {high}")
    if p["modulation"] not in MODULATION_CHOICES:
        raise ValueError(f"modulation must be one of {', '.join(MODULATION_CHOICES)}")
    if p["control"] not in CONTROL_CHOICES:
        raise ValueError(f"control must be one of {', '.join(CONTROL_CHOICES)}")
    if not p["repair"] and (p["tries"] > 1 or p["control"] != "assumed"):
        raise ValueError("More tries and the control message need error repair")
    if p["spreading"] and not p["uplink"]:
        raise ValueError("Spreading is only for the uplink")
    return p


def _settings(p: Mapping[str, Any]) -> JourneySettings:
    return JourneySettings(
        modulation=p["modulation"],
        es_n0_db=float(p["signal_db"]),
        seed=p["seed"],
        code_rate=CODE_RATE if p["repair"] else None,
        max_transmissions=p["tries"],
        control=None if p["control"] == "assumed" else p["control"],
        uplink=p["uplink"],
        dft_spreading=p["spreading"],
    )


def _words(text: StageText) -> dict[str, str]:
    return {name: getattr(text, name) for name in ("leadership", "analogy", "analogy_limit", "trade_off", "stem", "sme")}


def _numbers(values: np.ndarray) -> list[float]:
    return [round(float(v), 3) for v in values]


def _wave(samples: np.ndarray) -> dict[str, Any]:
    """Highest and lowest real part in each screen column, so a short peak is never lost."""
    parts = np.array_split(samples.real, min(WAVE_COLUMNS, samples.size))
    return {"kind": "wave", "count": int(samples.size), "low": _numbers(np.array([part.min() for part in parts])),
            "high": _numbers(np.array([part.max() for part in parts]))}


def _view(value: Any, flow: str, reference: np.ndarray | None = None) -> dict[str, Any]:
    """One object flow, reduced for a small screen. ``reference`` holds the bits it should have been."""
    if isinstance(value, str):
        return {"kind": "text", "text": value}
    if np.iscomplexobj(value):
        if value.ndim == 2:
            return {"kind": "grid", "rows": int(value.shape[0]), "columns": int(value.shape[1]),
                    "size": _numbers(np.abs(value).ravel())}
        if flow.endswith("waveform"):
            return _wave(value)
        shown = value[:SHOWN_POINTS]
        return {"kind": "points", "count": int(value.size), "x": _numbers(shown.real), "y": _numbers(shown.imag)}
    soft = value.dtype.kind == "f"  # log-likelihood ratios: below 0 means "probably 1", 0 means nothing is known
    bits = (value < 0.0).astype(np.uint8) if soft else value
    text = "".join("?" if soft and value[i] == 0.0 else str(int(bits[i])) for i in range(min(SHOWN_BITS, value.size)))
    view = {"kind": "bits", "count": int(value.size), "bits": text}
    if soft:
        view["unknown"] = int(np.count_nonzero(value == 0.0))
    if reference is not None:
        size = min(value.size, reference.size)  # zeros added after the message have nothing to be compared with
        known = value[:size] != 0.0 if soft else np.ones(size, dtype=bool)
        wrong = np.flatnonzero(known & (bits[:size] != reference[:size]))
        view["wrong"] = int(wrong.size)
        view["wrong_at"] = wrong[wrong < SHOWN_BITS].tolist()
    return view


def _reference(run: JourneyRun, stage_id: str) -> np.ndarray | None:
    if stage_id == "crc_check":
        return run.stages["source_bits"].after
    if stage_id == "demap" and run.coding is None:
        return run.stages["qam_map"].before
    sent = _SENT_AS.get(stage_id)
    return run.stages[sent].after if sent in run.stages else None


def _received(run: JourneyRun) -> list[dict[str, Any]] | None:
    """Each sent character with what arrived in its place, so a page can mark the damage where it is."""
    if "message" not in run.stages:
        return None
    raw = np.packbits(np.asarray(run.stages["message"].before, dtype=np.uint8)).tobytes()
    out, start = [], 0
    for char in run.sent:
        size = len(char.encode("utf-8"))
        piece = raw[start:start + size]
        start += size
        arrived = piece.decode("utf-8", errors="replace")
        ok = piece == char.encode("utf-8")  # the bytes: damage can also look like a sent replacement character
        out.append({"char": arrived if ok or (len(arrived) == 1 and arrived.isprintable()) else "\ufffd", "ok": ok})
    return out


def _try(run: JourneyRun, number: int) -> dict[str, Any]:
    stages: dict[str, Any] = {}
    chain = {stage.id: stage for stage in run.settings.chain}
    previous = None  # the reference of the stage before describes this stage's input
    for stage_id, data in run.stages.items():
        stage = chain[stage_id]
        reference = _reference(run, stage_id)
        after = _view(data.after, stage.produces, reference)
        before = _view(data.before, stage.receives)
        if previous is not None and previous["kind"] == before["kind"] == "bits" and previous["bits"][:1] and \
                previous["count"] == before["count"]:
            before = previous
        stages[stage_id] = {"before": before, "after": after,
                            "facts": {name: _fact(value) for name, value in data.facts.items()}}
        previous = after
    control = None if run.control is None else {
        "sent": run.control.coded_bits is not None, "read": not run.control.lost}
    return {
        "number": number,
        "transmitted": run.transmitted,
        "accepted": None if run.coding is None or "crc_check" not in run.stages else run.coding.accepted,
        "wrong_bits": int(run.wrong_bits.size),
        "message_bits": run.n_message_bits,
        "control": control,
        "received": _received(run),
        "stages": stages,
    }


def _fact(value: float | int) -> float | int:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"a stage reported a number that is not finite: {number!r}")
    return int(value) if number.is_integer() else round(number, 4)


def _stage(stage: Stage) -> dict[str, Any]:
    text = SPREADING_TEXTS[stage.id] if stage.spreading else STAGE_TEXTS[stage.id]
    return {"id": stage.id, "title": stage.title, "group": stage.group, "side": stage.side, "receives": stage.receives,
            "produces": stage.produces, "clause": stage.clause, "source": stage.source,
            "needs": "repair" if stage.coding else "spreading" if stage.spreading else None, "words": _words(text)}


def journey_lesson(params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run one message through the link. ``params`` may hold any of ``DEFAULTS``; bad values raise ``ValueError``."""
    p = _checked(params or {})
    settings = _settings(p)
    run = run_signal_journey(p["text"], settings)
    return {
        "schema": RESULT_SCHEMA,
        "inputs": p,
        "sender": settings.ends[0],
        "receiver": settings.ends[1],
        "chain": [_stage(stage) for stage in settings.chain],
        "tries": [_try(part, number) for number, part in enumerate(run.transmissions, start=1)],
        "words": {
            "uplink": _words(UPLINK_TEXT),
            "again": _words(SEND_AGAIN_TEXT),
            "control": _words(GRANT_TEXT if p["uplink"] else CONTROL_TEXT),
            "control_lost": _words(GRANT_LOST_TEXT if p["uplink"] else CONTROL_LOST_TEXT),
        },
    }
