"""Stage an explicit selection of reviewed Learn lessons for local release review."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path
import re
import tempfile


SCHEMA = "s3-learning-videos-v1"
EXTENSIONS = {"video": "mp4", "audio": "m4a", "captions": "vtt", "poster": "jpg"}
ID = r"[a-z0-9]+(?:-[a-z0-9]+)*"
CARD = re.compile(
    rf'^(?P<indent>[ \t]*)<article\b(?=[^>]* class="learn-video")'
    rf'(?=[^>]* id="lesson-(?P<id>{ID})")[^>]*>.*?</article>[ \t]*\n?',
    re.MULTILINE | re.DOTALL,
)
LINK = re.compile(rf'<a\b[^>]* href="#lesson-(?P<id>{ID})"[^>]*>(?P<text>.*?)</a>', re.DOTALL)
WATCH = re.compile(r"<p>\s*<strong>Watch now\.</strong>(?P<links>.*?)</p>", re.DOTALL)


@dataclass(frozen=True)
class Lesson:
    entry: dict
    payloads: dict[str, bytes]

    @property
    def id(self) -> str:
        return self.entry["id"]

    def asset_url(self, role: str) -> str:
        asset = self.entry["files"][role]
        return f"assets/learn/{asset['name']}?v={asset['sha256'][:16]}"


def _required_text(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid lesson {key}")
    return value


def read_lesson(directory: Path) -> Lesson:
    """Check a one-lesson builder manifest and its exact asset bytes."""
    catalog = json.loads((directory / "lessons.json").read_text(encoding="utf-8"))
    if not isinstance(catalog, dict) or catalog.get("schema") != SCHEMA:
        raise ValueError("Unsupported Learn lesson manifest")
    lessons = catalog.get("lessons")
    if not isinstance(lessons, list) or len(lessons) != 1 or not isinstance(lessons[0], dict):
        raise ValueError("Each input directory must contain exactly one lesson")
    selected = lessons[0]
    lesson_id = _required_text(selected, "id")
    if not re.fullmatch(ID, lesson_id):
        raise ValueError("Invalid lesson ID")
    entry = {key: _required_text(selected, key) for key in ("id", "title", "summary", "roadmap")}
    entry["voice"] = _required_text(catalog, "voice")
    duration = selected.get("duration_s")
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"{lesson_id}: invalid duration")
    transcript = selected.get("transcript")
    if not isinstance(transcript, list) or not transcript or any(
        not isinstance(paragraph, str) or not paragraph.strip() for paragraph in transcript
    ):
        raise ValueError(f"{lesson_id}: missing transcript")
    files = selected.get("files")
    if not isinstance(files, dict) or files.keys() != EXTENSIONS.keys():
        raise ValueError(f"{lesson_id}: expected video, audio, captions, and poster")

    payloads = {}
    verified = {}
    for role, suffix in EXTENSIONS.items():
        asset = files[role]
        name = f"{lesson_id}.{suffix}"
        if not isinstance(asset, dict) or asset.get("name") != name:
            raise ValueError(f"{lesson_id}: expected asset {name}")
        size, digest = asset.get("bytes"), asset.get("sha256")
        path = directory / name
        if (type(size) is not int or size <= 0 or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest) or path.is_symlink() or not path.is_file()):
            raise ValueError(f"{lesson_id}: invalid asset {name}")
        if path.stat().st_size != size:
            raise ValueError(f"{lesson_id}: byte count mismatch for {name}")
        data = path.read_bytes()
        if len(data) != size or sha256(data).hexdigest() != digest:
            raise ValueError(f"{lesson_id}: content hash mismatch for {name}")
        payloads[name] = data
        verified[role] = {"name": name, "bytes": size, "sha256": digest}
    entry.update(duration_s=duration, transcript=transcript, files=verified)
    return Lesson(entry, payloads)


def _lesson_card(lesson: Lesson, indent: str) -> str:
    entry = lesson.entry
    lesson_id = f"lesson-{lesson.id}"
    minutes, seconds = divmod(int(entry["duration_s"] + 0.5), 60)
    transcript = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in entry["transcript"])
    lines = [
        f'<article class="learn-video" id="{lesson_id}">',
        f'  <video controls preload="none" playsinline poster="{lesson.asset_url("poster")}"',
        f'         width="960" height="540" aria-describedby="{lesson_id}-summary {lesson_id}-voice">',
        f'    <source src="{lesson.asset_url("video")}" type="video/mp4">',
        f'    <track kind="captions" src="{lesson.asset_url("captions")}" srclang="en" label="English" default>',
        "  </video>",
        f'  <p class="learn-video-meta">{escape(entry["roadmap"])} · {minutes}:{seconds:02d}</p>',
        f'  <h3>{escape(entry["title"])}</h3>',
        f'  <p id="{lesson_id}-summary">{escape(entry["summary"])}</p>',
        f'  <p id="{lesson_id}-voice">{escape(entry["voice"])}</p>',
        f'  <p class="learn-video-links"><a href="{lesson.asset_url("audio")}">Listen to the audio only</a></p>',
        f'  <details class="learn-transcript"><summary>Read the transcript</summary>{transcript}</details>',
        "</article>",
    ]
    return "".join(f"{indent}{line}\n" for line in lines)


def _stage_page(page: str, selected: dict[str, Lesson], *, append_new: bool = False) -> tuple[str, list[Lesson]]:
    original_cards = list(CARD.finditer(page))
    known = {match["id"] for match in original_cards}
    missing = selected.keys() - known
    if missing and (not append_new or not original_cards):
        raise ValueError(f"No Learn card for {', '.join(sorted(missing))}")
    new_lessons = [lesson for lesson_id, lesson in selected.items() if lesson_id in missing]
    last_card = original_cards[-1].start() if original_cards else -1
    seen: set[str] = set()
    ordered = []

    def replace_card(match: re.Match) -> str:
        lesson_id = match["id"]
        if lesson_id in seen:
            raise ValueError(f"Duplicate Learn card for {lesson_id}")
        seen.add(lesson_id)
        lesson = selected.get(lesson_id)
        cards = [lesson] if lesson is not None else []
        if match.start() == last_card:
            cards.extend(new_lessons)
        ordered.extend(cards)
        return "".join(_lesson_card(card, match["indent"]) for card in cards)

    page = CARD.sub(replace_card, page)

    def replace_watch(match: re.Match) -> str:
        targets = [link["id"] for link in LINK.finditer(match["links"])]
        if not targets or all(lesson_id in selected for lesson_id in targets):
            return match[0]
        links = [
            f'<a href="#lesson-{lesson_id}">{escape(selected[lesson_id].entry["title"])}</a>'
            for lesson_id in targets if lesson_id in selected
        ]
        return "<p><strong>Watch now.</strong> " + " and ".join(links) + ".</p>" if links else ""

    page = WATCH.sub(replace_watch, page)

    def replace_link(match: re.Match) -> str:
        lesson_id = match["id"]
        if lesson_id in selected:
            return f'<a href="#lesson-{lesson_id}">{escape(selected[lesson_id].entry["title"])}</a>'
        return match["text"]

    page = LINK.sub(replace_link, page)
    page = page.replace("The narration uses a synthetic voice.", "Each lesson lists its narration credit.")
    return page, ordered


def stage_release(site_root: Path, lesson_dirs: list[Path], out: Path, *, append_new: bool = False) -> Path:
    """Write the Learn page and selected assets into a new overlay directory."""
    if out.exists() or out.is_symlink():
        raise ValueError("The output directory must be new")
    selected = {}
    for directory in lesson_dirs:
        lesson = read_lesson(directory)
        if lesson.id in selected:
            raise ValueError(f"Duplicate lesson input for {lesson.id}")
        selected[lesson.id] = lesson
    if not selected:
        raise ValueError("Select at least one lesson directory")
    page, ordered = _stage_page((site_root / "s3-learn.html").read_text(encoding="utf-8"), selected,
                                append_new=append_new)
    credits = {lesson.entry["voice"] for lesson in ordered}
    credit = next(iter(credits)) if len(credits) == 1 else "See the narration credit on each lesson."
    catalog = {"schema": SCHEMA, "voice": credit, "lessons": [lesson.entry for lesson in ordered]}

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".learn-release-", dir=out.parent) as workspace:
        overlay = Path(workspace) / "overlay"
        media = overlay / "assets" / "learn"
        media.mkdir(parents=True)
        for lesson in ordered:
            for name, data in lesson.payloads.items():
                (media / name).write_bytes(data)
        (media / "lessons.json").write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n",
                                            encoding="utf-8", newline="\n")
        (overlay / "s3-learn.html").write_text(page, encoding="utf-8", newline="\n")
        if out.exists() or out.is_symlink():
            raise ValueError("The output directory must be new")
        overlay.rename(out)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-root", type=Path, required=True)
    parser.add_argument("--lesson-dir", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--append-new", action="store_true", help="Append reviewed lessons without an existing Learn card")
    args = parser.parse_args(argv)
    try:
        stage_release(args.site_root, args.lesson_dir, args.out, append_new=args.append_new)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Staged reviewed Learn overlay in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
