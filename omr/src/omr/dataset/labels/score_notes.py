"""The notes and rests of one MusicXML measure, as the annotations need them."""

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite

from omr.dataset.labels.svg_page import Point


@dataclass(frozen=True, slots=True)
class ScoreNote:
    onset: Fraction
    duration: Fraction
    voice: str
    staff: int
    pitch: tuple[str, str, str]
    stem: str | None
    layout_position: Point | None
    # the MusicXML name of the note value, as "quarter" or "half"
    written_type: str | None
    # where the note stands in its first beam: "begin", "continue", "end", or None outside one
    beam: str | None = None
    tie_start: bool = False
    tie_stop: bool = False
    # where the note stands in a tuplet: "start", "stop", or None for neither
    tuplet: str | None = None
    # the phrasing slurs the note starts or stops, as (type, number)
    slurs: tuple[tuple[str, str], ...] = ()
    # a note the score sounds but draws without a head (notehead "none")
    hidden_head: bool = False


@dataclass(frozen=True, slots=True)
class ScoreRest:
    onset: Fraction
    duration: Fraction
    voice: str
    staff: int
    # a rest the score holds but does not draw
    printed: bool
    layout_position: Point | None
    written_type: str | None
    is_measure_rest: bool
    # where the rest stands in a tuplet: "start", "stop", or None for neither
    tuplet: str | None = None


def _timed_notes(
    *, measure: ET.Element, divisions: int
) -> list[tuple[ET.Element, Fraction, Fraction]]:
    """Each note and rest of the measure with when it starts and how long it lasts; the notes of a
    chord start with its first."""
    cursor: Fraction = Fraction()
    onset: Fraction = Fraction()
    timed: list[tuple[ET.Element, Fraction, Fraction]] = []
    for element in measure:
        if element.tag not in {"note", "forward", "backup"}:
            continue
        duration: Fraction = Fraction(element.findtext("duration", "0")) / divisions
        if element.tag == "backup":
            cursor -= duration
            continue
        if element.tag == "forward":
            cursor += duration
            continue
        if element.find("chord") is None or not timed:
            onset = cursor
            cursor += duration
        timed.append((element, onset, duration))
    return timed


def _layout_position(*, element: ET.Element) -> Point | None:
    x: float = float(element.get("default-x", "nan"))
    y: float = float(element.get("default-y", "nan"))
    return (x, y) if isfinite(x) and isfinite(y) else None


def read_rests(*, measure: ET.Element, divisions: int) -> list[ScoreRest]:
    """The measure's rests, the hidden ones too."""
    rests: list[ScoreRest] = []
    for element, onset, duration in _timed_notes(measure=measure, divisions=divisions):
        rest: ET.Element | None = element.find("rest")
        if rest is None:
            continue
        rests.append(
            ScoreRest(
                onset=onset,
                duration=duration,
                voice=element.findtext("voice", "1"),
                staff=int(element.findtext("staff", "1")),
                printed=element.get("print-object") != "no",
                layout_position=_layout_position(element=element),
                written_type=element.findtext("type") or None,
                is_measure_rest=rest.get("measure") == "yes",
                tuplet=next(
                    (
                        kind
                        for kind in ("start", "stop")
                        if element.find(f"notations/tuplet[@type='{kind}']") is not None
                    ),
                    None,
                ),
            )
        )
    return rests


def read_chords(*, measure: ET.Element, divisions: int) -> list[list[ScoreNote]]:
    """The measure's notes grouped by chord; a rest or a hidden note leaves its chord short."""
    chords: list[list[ScoreNote]] = []
    for element, onset, duration in _timed_notes(measure=measure, divisions=divisions):
        if element.find("chord") is None or not chords:
            chords.append([])
        pitch: ET.Element | None = element.find("pitch")
        if pitch is None or element.get("print-object") == "no":
            continue
        chords[-1].append(
            ScoreNote(
                onset=onset,
                duration=duration,
                voice=element.findtext("voice", "1"),
                staff=int(element.findtext("staff", "1")),
                pitch=(
                    pitch.findtext("step", ""),
                    pitch.findtext("alter", "0"),
                    pitch.findtext("octave", ""),
                ),
                stem=element.findtext("stem"),
                layout_position=_layout_position(element=element),
                written_type=element.findtext("type"),
                hidden_head=element.findtext("notehead") == "none",
                beam=element.findtext("beam[@number='1']"),
                tie_start=element.find("tie[@type='start']") is not None,
                tie_stop=element.find("tie[@type='stop']") is not None,
                slurs=tuple(
                    (slur.get("type", ""), slur.get("number", "1"))
                    for slur in element.findall("notations/slur")
                ),
                tuplet=next(
                    (
                        kind
                        for kind in ("start", "stop")
                        if element.find(f"notations/tuplet[@type='{kind}']") is not None
                    ),
                    None,
                ),
            )
        )
    return chords
