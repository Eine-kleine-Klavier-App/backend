"""Look for music repeated between pieces of different parts of ``split.json``.

Two things are compared from the MusicXML of each piece: the steps of its top line, aligned so
that a transposed or ornamented repeat still shows, and its measures taken whole. A pair is only
listed: whether it is the same work or a common figure is read by a person."""

import argparse
import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from fractions import Fraction
from itertools import combinations, pairwise
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from omr.read.rules.notes import SEMITONES

# a pair is listed from this alignment score, or from this share of equal measures
_SCORE: float = 17.0
_SHARE: float = 0.1
# a step repeated costs nothing less than a new one; a mismatch and a gap cost this much
_COST: float = 3.0

# a measure as its (onset, pitch)s
type _Measure = tuple[tuple[Fraction, int], ...]


def _measures(*, path: Path) -> list[_Measure]:
    part: ET.Element | None = ET.parse(path).getroot().find("part")
    if part is None:
        raise ValueError(f"{path} holds no part.")
    divisions: int = 1
    measures: list[_Measure] = []
    for measure in part.findall("measure"):
        time: Fraction = Fraction(0)
        before: Fraction = Fraction(0)
        notes: set[tuple[Fraction, int]] = set()
        for element in measure:
            length: Fraction = Fraction(int(element.findtext("duration", "0")), divisions)
            if element.tag == "attributes":
                divisions = int(element.findtext("divisions", str(divisions)))
            elif element.tag == "backup":
                time -= length
            elif element.tag == "forward":
                time += length
            elif element.tag == "note":
                chord: bool = element.find("chord") is not None
                start: Fraction = before if chord else time
                if not chord:
                    before, time = time, time + length
                pitch: ET.Element | None = element.find("pitch")
                if pitch is not None and element.find("grace") is None:
                    midi: int = (
                        12 * int(pitch.findtext("octave", "4"))
                        + SEMITONES[pitch.findtext("step", "C")]
                        + int(float(pitch.findtext("alter") or 0))
                    )
                    notes.add((start, midi))
        measures.append(tuple(sorted(notes)))
    return measures


def _melody(*, measures: Sequence[_Measure]) -> NDArray[np.int64]:
    """The steps of the top line, a figure of up to eight steps repeated back to back kept once."""
    line: list[int] = []
    for measure in measures:
        top: dict[Fraction, int] = {}
        for start, pitch in measure:
            top[start] = max(pitch, top.get(start, 0))
        line.extend(top[start] for start in sorted(top))
    steps: list[int] = [after - before for before, after in pairwise(line)]
    steps = [step for step in steps if step]
    index: int = 0
    while index < len(steps):
        for size in range(1, 9):
            while steps[index : index + size] == steps[index + size : index + 2 * size] and (
                index + 2 * size <= len(steps)
            ):
                del steps[index : index + size]
        index += 1
    return np.array(steps, dtype=np.int64)


def _aligned(*, first: NDArray[np.int64], second: NDArray[np.int64]) -> float:
    """The score of the best local alignment: a shared leap counts twice a shared step."""
    worth: NDArray[np.float64] = np.where(np.abs(second) <= 2, 1.0, 2.0)
    gaps: NDArray[np.float64] = _COST * np.arange(len(second) + 1, dtype=np.float64)
    row: NDArray[np.float64] = np.zeros(len(second) + 1)
    best: float = 0.0
    for step in first:
        following: NDArray[np.float64] = np.zeros(len(second) + 1)
        following[1:] = np.maximum(
            row[:-1] + np.where(second == step, worth, -_COST), row[1:] - _COST
        )
        following = np.maximum(following, 0)
        # gaps along the row, however long
        row = (np.maximum.accumulate(following + gaps) - gaps).astype(np.float64)
        best = max(best, float(row.max()))
    return best


def _whole(*, measure: _Measure) -> tuple[tuple[Fraction, int], ...] | None:
    """A measure from its lowest note; None when it holds too little to tell pieces apart."""
    if len(measure) < 4:
        return None
    lowest: int = min(pitch for _, pitch in measure)
    return tuple((start, pitch - lowest) for start, pitch in measure)


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exports", type=Path, help="folder of <piece>/score.musicxml, one font")
    parser.add_argument(
        "--split", type=Path, default=Path(__file__).parents[3] / "data" / "split.json"
    )
    args: argparse.Namespace = parser.parse_args()
    parts: dict[str, list[str]] = json.loads(args.split.read_text(encoding="utf-8"))

    part_of: dict[str, str] = {piece: part for part, pieces in parts.items() for piece in pieces}
    missing: list[str] = sorted(
        piece for piece in part_of if not (args.exports / piece / "score.musicxml").is_file()
    )
    if missing:
        parser.error(f"There is no MusicXML of {', '.join(missing)}.")
    measures: dict[str, list[_Measure]] = {
        piece: _measures(path=args.exports / piece / "score.musicxml") for piece in sorted(part_of)
    }
    melodies: dict[str, NDArray[np.int64]] = {
        piece: _melody(measures=held) for piece, held in measures.items()
    }
    wholes: dict[str, list[tuple[tuple[Fraction, int], ...]]] = {
        piece: [whole for measure in held if (whole := _whole(measure=measure)) is not None]
        for piece, held in measures.items()
    }
    listed: int = 0
    for first, second in combinations(sorted(part_of), 2):
        if part_of[first] == part_of[second]:
            continue
        score: float = _aligned(first=melodies[first], second=melodies[second])
        theirs: set[tuple[tuple[Fraction, int], ...]] = set(wholes[second])
        share: float = sum(whole in theirs for whole in wholes[first]) / max(1, len(wholes[first]))
        if score >= _SCORE or share >= _SHARE:
            listed += 1
            print(
                f"melody {score:6.0f}  same measures {share:4.0%}  "
                f"{first} ({part_of[first]})  ~  {second} ({part_of[second]})"
            )
    print(f"{len(part_of)} pieces, {listed} pairs across parts to read")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
