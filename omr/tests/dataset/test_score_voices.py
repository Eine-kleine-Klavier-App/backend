"""The clean input of the voices, read from small MusicXML files."""

from fractions import Fraction

import pytest

from omr.dataset.score_voices import LabelFix, ScoreMeasure
from omr.read.voices.strands import Strand
from tests.score_files import backup_xml, note_xml, read_measures


def _rest(*, duration: int, voice: int, staff: int, y: float, hidden: bool = False) -> str:
    return (
        f'<note default-y="{y}"' + (' print-object="no"' if hidden else "") + ">"
        f"<rest/><duration>{duration}</duration><voice>{voice}</voice><staff>{staff}</staff></note>"
    )


def test_a_beam_of_four_eighths_is_one_strand() -> None:
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                note_xml(step="C", octave=5, duration=1, beam="begin")
                + note_xml(step="D", octave=5, duration=1, beam="continue")
                + note_xml(step="E", octave=5, duration=1, beam="continue")
                + note_xml(step="F", octave=5, duration=1, beam="end")
                + note_xml(step="G", octave=5, duration=4)
                + backup_xml(duration=8)
                + note_xml(step="C", octave=3, duration=8, staff=2, voice=5, stem="down")
            ]
        ]
    )[0]
    upper: list[Strand] = [strand for strand in measure.measure.strands if strand.staff == 0]
    assert [len(strand.chords) for strand in upper] == [4, 1]
    assert upper[0].up
    # by start, the higher first: the beam, the lower staff's C3, then G5
    assert measure.note_voices == [["1:1"] * 4, ["1:5"], ["1:1"]]


def test_a_tie_over_the_barline_reaches_the_next_measure() -> None:
    measures: list[ScoreMeasure] = read_measures(
        parts=[
            [
                note_xml(step="C", octave=5, duration=4)
                + note_xml(step="D", octave=5, duration=4, tie="start"),
                note_xml(step="D", octave=5, duration=8, tie="stop"),
            ]
        ]
    )
    assert measures[0].measure.ties_out == [frozenset(), frozenset({0})]
    assert measures[1].measure.ties_out == [frozenset()]


def test_two_parts_are_two_staves_with_voices_kept_apart() -> None:
    measure: ScoreMeasure = read_measures(
        parts=[
            [note_xml(step="E", octave=5, duration=8, stem="up")],
            [note_xml(step="C", octave=3, duration=8, stem="down")],
        ]
    )[0]
    assert measure.note_voices == [["1:1"], ["2:1"]]
    assert measure.note_staves == [[0], [1]]
    assert measure.measure.strands[1].chords[0].pitch == 48


def test_hidden_rests_are_left_out_and_a_grace_note_goes_with_its_chord() -> None:
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                "<note><grace/><pitch><step>B</step><octave>4</octave></pitch>"
                "<voice>1</voice><stem>up</stem><staff>1</staff></note>"
                + note_xml(step="C", octave=5, duration=8)
                + backup_xml(duration=8)
                + _rest(duration=8, voice=2, staff=1, y=-30, hidden=True)
                + backup_xml(duration=8)
                + _rest(duration=8, voice=5, staff=2, y=-125)
            ]
        ]
    )[0]
    # the grace note B4 is a note of the C5's strand and adds nothing to its chord
    assert measure.note_voices == [["1:1", "1:1"]]
    chord = measure.measure.strands[0].chords[0]
    assert (chord.pitch, chord.size, chord.low, chord.high) == (72, 1, 72, 72)
    assert measure.measure.rests == [(0, 1, Fraction(0), Fraction(4), 0.0)]
    assert measure.rest_voices == ["1:5"]


def test_a_note_drawn_without_a_head_is_left_out_and_its_beam_kept() -> None:
    hidden: str = "<notehead>none</notehead>"
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                note_xml(step="C", octave=5, duration=1, beam="begin")
                + note_xml(step="E", octave=5, duration=1, beam="continue", extra=hidden)
                + note_xml(step="G", octave=5, duration=1, chord=True, extra=hidden)
                + note_xml(step="D", octave=5, duration=1, beam="continue")
                + note_xml(step="E", octave=5, duration=1, beam="end")
                + note_xml(step="F", octave=5, duration=4)
                + backup_xml(duration=8)
                + note_xml(step="C", octave=3, duration=8, staff=2, voice=5, stem="down")
            ]
        ]
    )[0]
    upper: list[Strand] = [strand for strand in measure.measure.strands if strand.staff == 0]
    # the beam keeps C5, D5 and E5; the headless E5 and G5 are not there
    assert [len(strand.chords) for strand in upper] == [3, 1]
    assert [chord.pitch for chord in upper[0].chords] == [72, 74, 76]


def test_a_rest_of_the_lower_staff_is_measured_from_its_own_middle_line() -> None:
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                note_xml(step="C", octave=5, duration=8)
                + backup_xml(duration=8)
                + _rest(duration=8, voice=5, staff=2, y=-125)
            ]
        ]
    )[0]
    assert measure.measure.rests == [(0, 1, Fraction(0), Fraction(4), 0.0)]


def test_the_notes_of_a_tuplet_are_one_strand() -> None:
    tuplet: str = (
        "<time-modification><actual-notes>3</actual-notes>"
        "<normal-notes>2</normal-notes></time-modification>"
    )
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                note_xml(
                    step="C",
                    octave=5,
                    duration=1,
                    extra=tuplet + '<notations><tuplet type="start"/></notations>',
                )
                + note_xml(step="D", octave=5, duration=1, extra=tuplet)
                + note_xml(
                    step="E",
                    octave=5,
                    duration=1,
                    extra=tuplet + '<notations><tuplet type="stop"/></notations>',
                )
                + note_xml(step="F", octave=5, duration=9)
            ]
        ],
        divisions=3,
    )[0]
    assert [len(strand.chords) for strand in measure.measure.strands] == [3, 1]


def test_a_phrasing_slur_joins_two_strands() -> None:
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                note_xml(
                    step="C",
                    octave=5,
                    duration=4,
                    extra='<notations><slur type="start" number="1"/></notations>',
                )
                + note_xml(
                    step="D",
                    octave=5,
                    duration=4,
                    extra='<notations><slur type="stop" number="1"/></notations>',
                )
            ]
        ]
    )[0]
    assert measure.measure.slurs == [(0, 1)]


def test_a_tuplet_that_opens_with_a_rest_holds_the_rest() -> None:
    tuplet: str = (
        "<time-modification><actual-notes>3</actual-notes>"
        "<normal-notes>2</normal-notes></time-modification>"
    )
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                "<note><rest/><duration>1</duration><voice>1</voice><staff>1</staff>"
                + tuplet
                + '<notations><tuplet type="start"/></notations></note>'
                + note_xml(step="D", octave=5, duration=1, extra=tuplet)
                + note_xml(
                    step="E",
                    octave=5,
                    duration=1,
                    extra=tuplet + '<notations><tuplet type="stop"/></notations>',
                )
                + note_xml(step="F", octave=5, duration=9)
            ]
        ],
        divisions=3,
    )[0]
    assert measure.measure.strands[0].rests == [0]
    assert measure.measure.rests == []


def test_a_beam_and_a_tuplet_begun_apart_make_one_strand() -> None:
    tuplet: str = (
        "<time-modification><actual-notes>3</actual-notes>"
        "<normal-notes>2</normal-notes></time-modification>"
    )
    # a beam of two eighths whose second note opens a triplet that goes on unbeamed
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                note_xml(step="C", octave=5, duration=3, beam="begin")
                + note_xml(
                    step="D",
                    octave=5,
                    duration=2,
                    beam="end",
                    extra=tuplet + '<notations><tuplet type="start"/></notations>',
                )
                + note_xml(step="E", octave=5, duration=2, extra=tuplet)
                + note_xml(
                    step="F",
                    octave=5,
                    duration=2,
                    extra=tuplet + '<notations><tuplet type="stop"/></notations>',
                )
                + note_xml(step="G", octave=5, duration=15)
            ]
        ],
        divisions=6,
    )[0]
    assert [len(strand.chords) for strand in measure.measure.strands] == [4, 1]


def test_the_notes_of_a_stemless_chord_are_strands_of_their_own() -> None:
    measure: ScoreMeasure = read_measures(
        parts=[
            [
                note_xml(step="C", octave=5, duration=8, stem=None)
                + note_xml(step="E", octave=5, duration=8, stem=None, chord=True)
            ]
        ]
    )[0]
    assert [len(strand.chords) for strand in measure.measure.strands] == [1, 1]


def test_a_label_fix_counts_a_voice_as_another_in_its_measure() -> None:
    # a line handed over from the lower staff's voice 5 to the upper staff's voice 2
    content: str = (
        note_xml(step="C", octave=5, duration=8, voice=1)
        + backup_xml(duration=8)
        + _rest(duration=4, voice=2, staff=1, y=-30, hidden=True)
        + note_xml(step="E", octave=4, duration=4, voice=2, stem="down")
        + backup_xml(duration=8)
        + note_xml(step="C", octave=4, duration=4, voice=5, staff=2)
        + _rest(duration=4, voice=5, staff=2, y=-100, hidden=True)
    )
    fix: LabelFix = LabelFix(
        piece="piece",
        measure="1",
        voice="1:2",
        becomes="1:5",
        notes=((Fraction(2), 64),),
        reason="one line over both staves",
    )
    measure: ScoreMeasure = read_measures(parts=[[content]], fixes=[fix])[0]
    assert measure.note_voices == [["1:1"], ["1:5"], ["1:5"]]
    assert read_measures(parts=[[content]])[0].note_voices == [["1:1"], ["1:5"], ["1:2"]]


def test_a_label_fix_whose_notes_are_not_there_stops_the_reading() -> None:
    fix: LabelFix = LabelFix(
        piece="piece",
        measure="1",
        voice="1:1",
        becomes="1:5",
        notes=((Fraction(0), 61),),
        reason="written for another version of the file",
    )
    with pytest.raises(ValueError):
        read_measures(parts=[[note_xml(step="C", octave=5, duration=8)]], fixes=[fix])
