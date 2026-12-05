"""Compose a two-staff score that holds every kind of sign many times, as MusicXML.

It is training material for the signs that real scores hardly use, not music.
"""

import argparse
import random
import xml.etree.ElementTree as ET
from pathlib import Path

from omr.read.rules.notes import STEPS

_MEASURES: int = 480
_SEED: int = 0
# a quarter note is this many divisions, so a 64th is one
_DIVISIONS: int = 16
# note values by length in divisions, the longest first
_VALUES: tuple[tuple[int, str], ...] = (
    (64, "whole"),
    (32, "half"),
    (16, "quarter"),
    (8, "eighth"),
    (4, "16th"),
    (2, "32nd"),
    (1, "64th"),
)
# a value this short, alone between rests, is drawn with a flag
_FLAGGED: int = 8
_TIMES: tuple[tuple[str, str, str | None], ...] = (
    ("4", "4", None),
    ("3", "4", None),
    ("5", "4", None),
    ("6", "8", None),
    ("7", "8", None),
    ("9", "8", None),
    ("12", "8", None),
    ("10", "8", None),
    ("11", "16", None),
    ("3", "2", None),
    ("2", "4", None),
    ("6", "4", None),
    ("15", "16", None),
    ("13", "8", None),
    ("4", "4", "common"),
    ("2", "2", "cut"),
)
_FIFTHS: tuple[int, ...] = (0, 3, -3, 7, -7, 1, -1, 5, -5, 0, 2, -2, 4, -4, 6, -6)
_CLEFS: tuple[tuple[str, str], ...] = (("G", "2"), ("C", "3"), ("F", "4"), ("C", "4"))
# the accidental's name, how far it moves the note, whether it stands in parentheses
_ACCIDENTALS: tuple[tuple[str, int, bool], ...] = (
    ("flat", -1, False),
    ("natural", 0, False),
    ("sharp", 1, False),
    ("double-sharp", 2, False),
    ("flat-flat", -2, False),
    ("sharp", 1, True),
    ("flat", -1, True),
    ("natural", 0, True),
)
_OCTAVES: tuple[tuple[int, ...], ...] = ((4, 4, 5, 5, 6), (2, 2, 3, 3, 4))
_VOICES: tuple[str, str] = ("1", "5")


def _add(*, parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    element: ET.Element = ET.SubElement(parent, tag)
    element.text = text
    return element


def _add_note(
    *,
    measure: ET.Element,
    staff: int,
    length: int,
    value: str,
    rng: random.Random,
    rest: bool,
    accidental: tuple[str, int, bool] | None = None,
) -> None:
    note: ET.Element = _add(parent=measure, tag="note")
    if rest:
        _add(parent=note, tag="rest")
    else:
        pitch: ET.Element = _add(parent=note, tag="pitch")
        _add(parent=pitch, tag="step", text=rng.choice(STEPS))
        if accidental is not None:
            _add(parent=pitch, tag="alter", text=str(accidental[1]))
        _add(parent=pitch, tag="octave", text=str(rng.choice(_OCTAVES[staff])))
    _add(parent=note, tag="duration", text=str(length))
    _add(parent=note, tag="voice", text=_VOICES[staff])
    _add(parent=note, tag="type", text=value)
    if accidental is not None and not rest:
        sign: ET.Element = _add(parent=note, tag="accidental", text=accidental[0])
        if accidental[2]:
            sign.set("parentheses", "yes")
    if not rest and length < _VALUES[0][0]:
        _add(parent=note, tag="stem", text=rng.choice(("up", "down")))
    _add(parent=note, tag="staff", text=str(staff + 1))


def _add_octave_line(*, measure: ET.Element, kind: str, size: int) -> None:
    direction: ET.Element = _add(parent=measure, tag="direction")
    direction.set("placement", "above")
    shift: ET.Element = _add(
        parent=_add(parent=direction, tag="direction-type"), tag="octave-shift"
    )
    shift.set("type", kind)
    shift.set("size", str(size))
    _add(parent=direction, tag="staff", text="1")


def _write_all_signs(*, path: Path) -> None:
    """Write the score to ``path``; the same file every time."""
    rng: random.Random = random.Random(_SEED)
    score: ET.Element = ET.Element("score-partwise", version="4.0")
    part_list: ET.Element = _add(parent=score, tag="part-list")
    score_part: ET.Element = _add(parent=part_list, tag="score-part")
    score_part.set("id", "P1")
    _add(parent=score_part, tag="part-name", text="Piano")
    part: ET.Element = _add(parent=score, tag="part")
    part.set("id", "P1")

    length: int = 0
    accidentals: int = 0
    for index in range(_MEASURES):
        measure: ET.Element = _add(parent=part, tag="measure")
        measure.set("number", str(index + 1))
        attributes: ET.Element = ET.Element("attributes")
        if index == 0:
            _add(parent=attributes, tag="divisions", text=str(_DIVISIONS))
        if index % 6 == 0:
            key: ET.Element = _add(parent=attributes, tag="key")
            _add(parent=key, tag="fifths", text=str(_FIFTHS[index // 6 % len(_FIFTHS)]))
        if index % 4 == 0:
            beats: str
            beat_type: str
            symbol: str | None
            beats, beat_type, symbol = _TIMES[index // 4 % len(_TIMES)]
            time: ET.Element = _add(parent=attributes, tag="time")
            if symbol is not None:
                time.set("symbol", symbol)
            _add(parent=time, tag="beats", text=beats)
            _add(parent=time, tag="beat-type", text=beat_type)
            length = int(beats) * _VALUES[0][0] // int(beat_type)
        if index == 0:
            _add(parent=attributes, tag="staves", text="2")
        if index % 5 == 0:
            for staff in range(2):
                sign: str
                line: str
                # the two staves start as treble and bass and then walk through the others
                sign, line = _CLEFS[(index // 5 + 2 * staff) % len(_CLEFS)]
                clef: ET.Element = _add(parent=attributes, tag="clef")
                clef.set("number", str(staff + 1))
                _add(parent=clef, tag="sign", text=sign)
                _add(parent=clef, tag="line", text=line)
        if len(attributes):
            measure.append(attributes)

        octave_size: int = 8 if index % 16 < 8 else 15
        if index % 8 == 3:
            _add_octave_line(measure=measure, kind="down", size=octave_size)
        for staff in range(2):
            filled: int = 0
            # the first note of the staff carries the measure's accidental
            accidental: tuple[str, int, bool] | None = _ACCIDENTALS[accidentals % len(_ACCIDENTALS)]
            accidentals += 1
            while filled < length:
                fitting: list[tuple[int, str]] = [
                    item for item in _VALUES if item[0] <= length - filled
                ]
                value_length: int
                value: str
                value_length, value = rng.choice(fitting)
                paired: bool = value_length <= _FLAGGED and 2 * value_length <= length - filled
                rest: bool = accidental is None and not paired and rng.random() < 0.5
                _add_note(
                    measure=measure,
                    staff=staff,
                    length=value_length,
                    value=value,
                    rng=rng,
                    rest=rest,
                    accidental=accidental,
                )
                filled += value_length
                accidental = None
                if paired:
                    # a rest after a short note keeps it from being beamed with the next
                    _add_note(
                        measure=measure,
                        staff=staff,
                        length=value_length,
                        value=value,
                        rng=rng,
                        rest=True,
                    )
                    filled += value_length
            if staff == 0:
                if index % 8 == 3:
                    _add_octave_line(measure=measure, kind="stop", size=octave_size)
                _add(parent=_add(parent=measure, tag="backup"), tag="duration", text=str(length))

    ET.ElementTree(score).write(path, encoding="utf-8", xml_declaration=True)


def main() -> int:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="MusicXML file to write")
    args: argparse.Namespace = parser.parse_args()
    _write_all_signs(path=args.output)
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
