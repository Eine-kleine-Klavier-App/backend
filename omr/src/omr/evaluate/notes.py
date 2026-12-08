"""Compare the notes and rests read from whole pieces with their MusicXML: the written length and
the pitch of every notehead, from the labels or from what the two networks give."""

import argparse
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from omr.dataset.export.export_folder import export_of
from omr.dataset.labels.formats import AnnotatedPage
from omr.dataset.pages import LabelledPage
from omr.evaluate.heads import HEAD_TOLERANCE, LabelledHead, labelled_heads, read_near
from omr.evaluate.pieces import (
    LabelledPiece,
    add_page_flags,
    pages_and_networks,
    pages_by_piece,
    read_labelled_piece,
)
from omr.evaluate.truth import TrueNotes, true_measures, true_notes
from omr.read.networks import Networks
from omr.read.rules.measures import Measure
from omr.read.rules.notes import MeasureNotes, Note

_GROUPS: tuple[str, ...] = ("plain", "after a tie", "under an octave line", "in a tuplet")
_VERDICTS: tuple[str, ...] = ("right", "length", "pitch", "staff", "not found")


@dataclass(slots=True)
class _Counts:
    """What the check finds over all pieces: of the notes, (group, verdict); of the rests, what was
    true, found and made up; heads read where the score has none, and grace notes read as notes;
    measures with all notes right, and all measures with notes; and the notes read wrong."""

    notes: Counter[tuple[str, str]] = field(default_factory=Counter)
    rests: Counter[str] = field(default_factory=Counter)
    strays: Counter[str] = field(default_factory=Counter)
    whole_measures: Counter[str] = field(default_factory=Counter)
    examples: list[dict[str, Any]] = field(default_factory=list)


def _grade_heads(
    *,
    path: Path,
    heads: Mapping[int, LabelledHead],
    notes: Sequence[Note],
    truth: TrueNotes,
    counts: _Counts,
) -> None:
    """Grade the notes read at each labelled head of a page against the score, and count the
    measures whose notes are all right."""
    spots: NDArray[np.float64] = np.array(
        [(note.x, note.y) for note in notes], dtype=np.float64
    ).reshape(-1, 2)
    good: dict[int, bool] = {}
    for head in heads.values():
        # what the head says: (value, step, alter, octave, staff) of each of its notes in
        # the score, and the measure and group of the last of them
        expected: set[tuple[Fraction, str, int, int, int]] = set()
        index: int = 0
        group: str = ""
        for label in head.notes:
            step: str
            alter: str
            octave: str
            step, alter, octave = label["pitch"]
            key = (
                label["measure"],
                label["staff"],
                label["voice"],
                Fraction(label["onset"]),
                (step, alter, octave),
            )
            if key not in truth.notes:
                continue
            value: Fraction
            tuplet: bool
            value, tuplet = truth.notes[key]
            expected.add((value, step, int(alter), int(octave), label["staff"] - 1))
            index = truth.numbers[label["measure"]]
            group = (
                "under an octave line"
                if index in truth.shifted
                else "after a tie"
                if index in truth.tied
                else "in a tuplet"
                if tuplet
                else "plain"
            )
        if not expected:
            continue
        near: list[Note] = [notes[number] for number in read_near(spots=spots, centre=head.centre)]
        got: set[tuple[Fraction, str, int, int, int]] = {
            (note.value, note.step, note.alter, note.octave, note.staff) for note in near
        }
        verdict: str = "right"
        if not near:
            verdict = "not found"
        elif {g[0] for g in got} != {e[0] for e in expected}:
            verdict = "length"
        elif {g[4] for g in got} != {e[4] for e in expected}:
            verdict = "staff"
        elif {g[1:4] for g in got} != {e[1:4] for e in expected}:
            verdict = "pitch"
        counts.notes[(group, verdict)] += len(expected)
        good[index] = good.get(index, True) and verdict == "right"
        if verdict != "right":
            counts.examples.append(
                {
                    "page": str(path),
                    "measure": index + 1,
                    "group": group,
                    "verdict": verdict,
                    "centre": head.centre.tolist(),
                    "true": sorted(str(e) for e in expected),
                    "read": sorted(str(g) for g in got),
                }
            )
    counts.whole_measures["right"] += sum(good.values())
    counts.whole_measures["all"] += len(good)


def _grade_strays(
    *, data: AnnotatedPage, page: LabelledPage, notes: Sequence[Note], counts: _Counts
) -> None:
    """Count the heads read where the page has no note of the score, and the grace notes read as
    notes."""
    boxes: dict[int, list[int]] = {
        symbol["id"]: symbol["bbox"] for symbol in data["symbols"] if symbol["class"] == "notehead"
    }
    true_heads: NDArray[np.float64] = np.array(
        [
            (
                (box[0] + box[2]) / 2 * page.scale[0],
                (box[1] + box[3]) / 2 * page.scale[1],
            )
            for box in boxes.values()
        ],
        dtype=np.float64,
    ).reshape(-1, 2)
    graces: set[int] = {
        label["head_id"]
        for label in data["notes"]
        if label["head_id"] is not None and label["duration"] == "0"
    }
    for x, y in {(note.x, note.y) for note in notes}:
        apart: NDArray[np.float64] = np.linalg.norm(true_heads - (x, y), axis=1)
        if not apart.size or apart.min() > HEAD_TOLERANCE:
            counts.strays["made up"] += 1
        elif list(boxes)[int(apart.argmin())] in graces:
            counts.strays["grace notes read as notes"] += 1


def _grade_rests(
    *,
    places: Sequence[tuple[float, float, float]],
    measures: Sequence[Measure],
    found: Sequence[MeasureNotes],
    truth: TrueNotes,
    first: int,
    counts: _Counts,
) -> None:
    """Count the rests read in the measures found on a page against the score. ``places`` are the
    true measures of the page, the first of them measure ``first`` of the piece."""
    taken: set[int] = set()
    for position, (left, right, middle) in enumerate(places):
        for own, measure in enumerate(measures):
            if (
                own not in taken
                and measure.system.upper.lines[0] <= middle <= measure.system.lower.lines[-1]
                and left < (measure.left + measure.right) / 2 < right
            ):
                taken.add(own)
                index = first + position
                written: Counter[tuple[int, Fraction]] = Counter(
                    (rest.staff, rest.value) for rest in found[own].rests
                )
                for staff_index in truth.full_rests[index]:
                    counts.rests["full-measure rests"] += 1
                    if written[(staff_index, Fraction(4))]:
                        counts.rests["full-measure rests found"] += 1
                        written[(staff_index, Fraction(4))] -= 1
                shared: int = sum((written & truth.rests[index]).values())
                counts.rests["rests"] += sum(truth.rests[index].values())
                counts.rests["rests found"] += shared
                counts.rests["rests made up"] += sum(written.values()) - shared
                break


def _report(*, counts: _Counts, pieces: int, output: Path | None) -> None:
    """Print the counts, and write them with the examples to ``output`` as JSON."""
    print(f"{pieces} pieces")
    print(f"  {'notes':22s} " + " ".join(f"{verdict:>10s}" for verdict in _VERDICTS))
    for group in _GROUPS:
        total: int = sum(counts.notes[(group, verdict)] for verdict in _VERDICTS)
        if total:
            print(
                f"  {group:22s} "
                + " ".join(f"{counts.notes[(group, verdict)]:10d}" for verdict in _VERDICTS)
                + f"   right {100 * counts.notes[(group, 'right')] / total:.2f}%"
            )
    graces_read: int = counts.strays["grace notes read as notes"]
    print(f"  heads made up {counts.strays['made up']}, grace notes read as notes {graces_read}")
    right_measures: int = counts.whole_measures["right"]
    print(f"  measures with every note right: {right_measures} of {counts.whole_measures['all']}")
    rests: Counter[str] = counts.rests
    made_up: int = rests["rests made up"]
    print(
        f"  rests {rests['rests found']} of {rests['rests']} right, made up {made_up};"
        f" full-measure {rests['full-measure rests found']} of {rests['full-measure rests']}"
    )
    if output:
        output.write_text(
            json.dumps(
                {
                    "notes": {
                        f"{group}: {verdict}": n for (group, verdict), n in counts.notes.items()
                    },
                    "rests": dict(counts.rests),
                    "strays": dict(counts.strays),
                    "measures": dict(counts.whole_measures),
                    "examples": counts.examples,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    add_page_flags(parser=parser)
    args: argparse.Namespace = parser.parse_args()
    paths: list[Path]
    networks: Networks | None
    paths, networks = pages_and_networks(parser=parser, args=args)

    pieces: dict[Path, list[Path]] = pages_by_piece(paths=paths)
    counts: _Counts = _Counts()
    for folder, ordered in pieces.items():
        truth: TrueNotes = true_notes(export=export_of(labels=folder))
        piece: LabelledPiece = read_labelled_piece(
            folder=folder, paths=ordered, networks=networks, cache=args.cache
        )
        before: int = 0
        for path, page, item in zip(ordered, piece.pages, piece.reading.pages, strict=True):
            notes: list[Note] = [note for measure in item.notes for note in measure.notes]
            data: AnnotatedPage = piece.annotations["pages"][int(path.stem.rpartition("-")[2]) - 1]
            _grade_heads(
                path=path,
                heads=labelled_heads(page_data=data, scale=page.scale),
                notes=notes,
                truth=truth,
                counts=counts,
            )
            _grade_strays(data=data, page=page, notes=notes, counts=counts)
            # rests, in the measures found on the page
            places: list[tuple[float, float, float]] = true_measures(path=path, page=page)
            _grade_rests(
                places=places,
                measures=item.measures,
                found=item.notes,
                truth=truth,
                first=before,
                counts=counts,
            )
            before += len(places)

    _report(counts=counts, pieces=len(pieces), output=args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
