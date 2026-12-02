"""Import whole PDF files the way the app does and compare them with their MusicXML.

Run with the app's own interpreter (``.venv``) from the repository's root,
with the recognition service running (``make run-omr``): each ``export`` folder holds
``score.pdf`` and ``score.musicxml``."""

import argparse
import asyncio
import json
from collections import Counter
from collections.abc import Sequence
from difflib import SequenceMatcher
from fractions import Fraction
from itertools import permutations
from pathlib import Path
from time import perf_counter

import httpx

from piano_app.adapters.outbound.importers.musicxml.reader import MusicXmlReader
from piano_app.adapters.outbound.importers.pdf.reader import PdfReader
from piano_app.application.contracts.importing import (
    ImportRefusedError,
    SourceNote,
    SourceScore,
)
from piano_app.application.use_cases.score.import_score.builder import BuiltScore, ScoreBuilder
from piano_app.application.use_cases.score.import_score.compare import ScoreComparer
from piano_app.domain.score.document.services.mutation import build_compiler, build_engine

# what a note is matched by
_Key = tuple[int, int, str, int, int]


def _aligned(*, read: SourceScore, truth: SourceScore) -> list[int]:
    """For each measure read, the measure of the file it stands for: by their pitches, so that one
    measure missed or made up does not shift all that follow."""
    contents: list[list[tuple[tuple[int, str, int], ...]]] = [
        [
            tuple(
                sorted(
                    (note.staff, note.pitch.step, note.pitch.octave)
                    for note in measure.notes
                    if note.pitch is not None and not note.is_grace
                )
            )
            for measure in score.measures
        ]
        for score in (read, truth)
    ]
    places: list[int] = [-1] * len(read.measures)
    for tag, first, end, other, last in SequenceMatcher(
        None, contents[0], contents[1], autojunk=False
    ).get_opcodes():
        if tag in ("equal", "replace"):
            for offset in range(min(end - first, last - other)):
                places[first + offset] = other + offset
    return places


def _notes(score: SourceScore, places: Sequence[int]) -> dict[_Key, list[SourceNote]]:
    """The pitched notes by measure, staff and written pitch, in the order they start."""
    found: dict[_Key, list[SourceNote]] = {}
    for place, measure in zip(places, score.measures, strict=True):
        for note in measure.notes:
            if note.pitch is None or note.is_grace:
                continue
            key: _Key = (
                place,
                note.staff,
                note.pitch.step,
                note.pitch.alter,
                note.pitch.octave,
            )
            found.setdefault(key, []).append(note)
    for notes in found.values():
        notes.sort(key=lambda note: note.onset)
    return found


def _grouped(*, pairs: Counter[tuple[int, int]]) -> int:
    """How many notes of a measure keep their voice when the numbers read are matched to those of
    the file the best way, one to one: a voice's number does not matter, who is in it does.
    ``pairs`` counts the notes by (voice read, voice of the file)."""
    read: list[int] = sorted({mine for mine, _ in pairs})
    file: list[int] = sorted({theirs for _, theirs in pairs})
    # voices read beyond those of the file are matched to none
    choices: list[int] = file + [0] * max(0, len(read) - len(file))
    return max(
        sum(pairs[(mine, theirs)] for mine, theirs in zip(read, order, strict=True))
        for order in permutations(choices, len(read))
    )


def _marks(score: SourceScore, places: Sequence[int]) -> dict[str, Counter[tuple[object, ...]]]:
    """The ties, slurs and octave lines of a score, each by where it stands."""
    marks: dict[str, Counter[tuple[object, ...]]] = {
        "ties": Counter(),
        "slur ends": Counter(),
        "octave lines": Counter(),
    }
    for place, measure in zip(places, score.measures, strict=True):
        for note in measure.notes:
            if note.tie_start and note.pitch is not None:
                marks["ties"][(place, note.staff, note.pitch, note.onset)] += 1
        for slur in measure.slurs:
            marks["slur ends"][(place, slur.staff, slur.kind, slur.onset)] += 1
        for shift in measure.octave_shifts:
            if shift.kind != "stop":
                marks["octave lines"][(place, shift.staff, shift.kind)] += 1
    return marks


async def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exports", type=Path, nargs="+", help="folders of one exported piece")
    parser.add_argument("--service", default="http://localhost:8100", help="recognition service")
    parser.add_argument("--output", type=Path, help="file for the numbers as JSON")
    args: argparse.Namespace = parser.parse_args()
    client: httpx.AsyncClient = httpx.AsyncClient(base_url=args.service, timeout=1800)
    reader: PdfReader = PdfReader(client=client)
    builder: ScoreBuilder = ScoreBuilder(engine=build_engine(), compiler=build_compiler())

    total: Counter[str] = Counter()
    for export in args.exports:
        name: str = f"{export.parent.name}/{export.name}"
        started: float = perf_counter()
        truth: SourceScore = await MusicXmlReader().read(
            data=(export / "score.musicxml").read_bytes(), filename="score.musicxml"
        )
        own: range = range(len(truth.measures))
        try:
            read: SourceScore = await reader.read(
                data=(export / "score.pdf").read_bytes(), filename="score.pdf"
            )
            built: BuiltScore = builder.build(source=read)
        except ImportRefusedError as refused:
            print(f"{name}: refused: {refused.reason}")
            # nothing of a refused piece is right
            total["refused"] += 1
            total["measures"] += len(truth.measures)
            total["notes"] += sum(len(notes) for notes in _notes(truth, own).values())
            continue
        seconds: float = perf_counter() - started
        places: list[int] = _aligned(read=read, truth=truth)

        piece: Counter[str] = Counter()
        wanted: dict[_Key, list[SourceNote]] = _notes(truth, own)
        got: dict[_Key, list[SourceNote]] = _notes(read, places)
        # by measure, (voice read, voice of the file) of all its notes and of those right otherwise
        voices: dict[int, Counter[tuple[int, int]]] = {}
        right_voices: dict[int, Counter[tuple[int, int]]] = {}
        # the same of the notes right otherwise, by staff over the whole piece
        right_by_staff: dict[int, Counter[tuple[int, int]]] = {}
        for key, notes in wanted.items():
            left: list[SourceNote] = list(got.get(key, []))
            for note in notes:
                piece["notes"] += 1
                if not left:
                    continue
                # the read note that agrees best with this one
                best: SourceNote = min(
                    left,
                    key=lambda item: (item.onset != note.onset, item.duration != note.duration),
                )
                left.remove(best)
                piece["pitch found"] += 1
                same_start: bool = best.onset == note.onset
                piece["start right"] += same_start
                piece["length right"] += best.duration == note.duration
                piece["right but for the voice"] += same_start and best.duration == note.duration
                voices.setdefault(key[0], Counter())[(best.voice, note.voice)] += 1
                if same_start and best.duration == note.duration:
                    right_voices.setdefault(key[0], Counter())[(best.voice, note.voice)] += 1
                    right_by_staff.setdefault(key[1], Counter())[(best.voice, note.voice)] += 1
        piece["voice grouped right"] = sum(_grouped(pairs=pairs) for pairs in voices.values())
        piece["all right, voices by grouping"] = sum(
            _grouped(pairs=pairs) for pairs in right_voices.values()
        )
        # with the numbers matched once for each staff of the piece, not in every measure
        piece["all right, voices by grouping over the piece"] = sum(
            _grouped(pairs=pairs) for pairs in right_by_staff.values()
        )
        piece["read notes"] = sum(len(notes) for notes in got.values())
        piece["measures"] = len(truth.measures)
        piece["measures read"] = len(read.measures)
        # a measure is right when its notes are the file's, with their starts and lengths
        piece["measures right"] = sum(
            Counter(
                (n.staff, n.pitch, n.onset, n.duration)
                for n in mine.notes
                if n.pitch is not None and not n.is_grace
            )
            == Counter(
                (n.staff, n.pitch, n.onset, n.duration)
                for n in truth.measures[place].notes
                if n.pitch is not None and not n.is_grace
            )
            for mine, place in zip(read.measures, places, strict=True)
            if place >= 0
        )
        piece["issues of the reading"] = len(read.issues)
        piece["issues of the build"] = len(built.issues) - len(read.issues)
        piece["differences from the draft"] = len(
            ScoreComparer().compare(document=built.document, source=read)
        ) - len(read.issues)
        found: dict[str, Counter[tuple[object, ...]]] = _marks(read, places)
        for kind, true_marks in _marks(truth, own).items():
            piece[f"{kind}: right"] = sum((found[kind] & true_marks).values())
            piece[f"{kind}: in the file"] = sum(true_marks.values())
            piece[f"{kind}: made up"] = sum((found[kind] - true_marks).values())
        total.update(piece)
        grouped: str = (
            f"{Fraction(piece['all right, voices by grouping'], max(1, piece['notes'])) * 100:.1f}"
        )
        over: int = piece["all right, voices by grouping over the piece"]
        over_piece: str = f"{Fraction(over, max(1, piece['notes'])) * 100:.1f}"
        print(
            f"{name}: {seconds:.0f} s; measures {piece['measures read']}/{piece['measures']},"
            f" right {piece['measures right']}; notes right {grouped}% (voices by grouping;"
            f" {over_piece}% numbered once for the piece);"
            f" build issues {piece['issues of the build']},"
            f" draft differences {piece['differences from the draft']}",
            flush=True,
        )
        for message, count in Counter(
            issue.message for issue in built.issues[len(read.issues) :]
        ).most_common(3):
            print(f"    {count} x {message}")

    await client.aclose()
    print("total:", dict(total))
    if args.output:
        args.output.write_text(json.dumps(total, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
