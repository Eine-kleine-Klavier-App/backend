"""The rests and notes of a MusicXML measure of two voices: one rest drawn for both, one rest
not drawn."""

import xml.etree.ElementTree as ET
from fractions import Fraction

from omr.dataset.labels.score_notes import ScoreRest, read_chords, read_rests
from tests.dataset.labels.measures import TWO_VOICES


def test_every_rest_with_its_time_voice_and_whether_it_is_drawn() -> None:
    rests: list[ScoreRest] = read_rests(measure=ET.fromstring(TWO_VOICES), divisions=1)
    assert [(rest.onset, rest.duration, rest.voice, rest.printed) for rest in rests] == [
        (Fraction(1), Fraction(1), "1", True),
        (Fraction(0), Fraction(1), "2", False),
        (Fraction(1), Fraction(1), "2", True),
    ]


def test_the_notes_keep_their_starts() -> None:
    chords: list[list[object]] = [
        [(note.onset, note.voice) for note in chord]
        for chord in read_chords(measure=ET.fromstring(TWO_VOICES), divisions=1)
    ]
    assert chords == [
        [(Fraction(0), "1")],
        [],
        [(Fraction(2), "1")],
        [],
        [],
        [(Fraction(2), "2")],
    ]
