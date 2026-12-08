"""Voices in hand-made measures of 4/4."""

import unittest
from collections.abc import Sequence
from fractions import Fraction

from omr.beam.seating import Seating, VoiceEnds, assign_voices, seat
from omr.read.rules.links import Beam, Curve, Links, Stem
from omr.read.rules.notes import MeasureNotes, Note, Rest
from omr.read.rules.timing import MeasureTimes
from omr.read.voices.held import VoiceEnd
from omr.read.voices.measure_voices import MeasureVoices
from omr.read.voices.strands import MeasureInput, measure_inputs_of

# (start, value, pitch step, octave, stem up)
_Chord = tuple[str, str, str, int, bool]
# the chords of a measure and its rests as (start, value, height above the middle line)
_Measure = tuple[Sequence[_Chord], Sequence[tuple[str, str, float]]]


def _page(
    *,
    measures: Sequence[_Measure],
    beams: Sequence[Beam] = (),
    curves: Sequence[Curve] = (),
    staff: int = 0,
) -> tuple[Links, list[MeasureNotes], list[MeasureTimes]]:
    """A page of measures, one chord of one note on its own stem for each entry; heads and stems
    are numbered over the page."""
    notes: list[MeasureNotes] = []
    times: list[MeasureTimes] = []
    stems: list[Stem] = []
    for chords, rests in measures:
        notes.append(
            MeasureNotes(
                tuple(
                    Note(
                        head=len(stems) + number,
                        staff=staff,
                        x=float(len(stems) + number),
                        y=0,
                        value=Fraction(value),
                        dots=0,
                        stem=len(stems) + number,
                        step=step,
                        alter=0,
                        octave=octave,
                    )
                    for number, (_, value, step, octave, _) in enumerate(chords)
                ),
                tuple(
                    Rest(staff=staff, x=0, y=0, value=Fraction(value), dots=0, height=height)
                    for _, value, height in rests
                ),
            )
        )
        times.append(
            MeasureTimes(
                notes=tuple(Fraction(start) for start, *_ in chords),
                rests=tuple(Fraction(start) for start, _, _ in rests),
                filling=frozenset(),
                doubts=(),
                past=frozenset(
                    number
                    for number, (start, value, *_) in enumerate(chords)
                    if Fraction(start) + Fraction(value) > 4
                ),
            )
        )
        stems.extend(
            Stem(0, 0, 0, up, 0, (len(stems) + number,)) for number, (*_, up) in enumerate(chords)
        )
    links: Links = Links(
        shape=(300, 600),
        staves=[],
        heads=[],
        stems=stems,
        rests=[],
        signs=[],
        lines=[],
        beams=beams,
        doubts=[],
        curves=curves,
    )
    return links, notes, times


def _voices(
    *,
    measures: Sequence[_Measure],
    beams: Sequence[Beam] = (),
    curves: Sequence[Curve] = (),
    staff: int = 0,
    ends: VoiceEnds | None = None,
) -> list[MeasureVoices]:
    links, notes, times = _page(measures=measures, beams=beams, curves=curves, staff=staff)
    return assign_voices(
        links=links,
        notes=notes,
        times=times,
        lengths=[Fraction(4)] * len(measures),
        ends=VoiceEnds() if ends is None else ends,
    )


class CertainTests(unittest.TestCase):
    def test_what_sounds_at_once_takes_two_voices_by_the_stems(self) -> None:
        found: MeasureVoices = _voices(
            measures=[
                (
                    [
                        ("0", "2", "E", 5, True),
                        ("2", "2", "D", 5, True),
                        ("0", "1", "G", 4, False),
                        ("1", "1", "A", 4, False),
                        ("2", "1", "B", 4, False),
                        ("3", "1", "A", 4, False),
                    ],
                    [],
                )
            ]
        )[0]

        self.assertEqual(found.notes, (1, 1, 2, 2, 2, 2))

    def test_the_lower_staff_counts_from_five(self) -> None:
        found: MeasureVoices = _voices(measures=[([("0", "4", "C", 3, True)], [])], staff=1)[0]

        self.assertEqual(found.notes, (5,))

    def test_a_beam_keeps_its_notes_and_the_rest_between_them_together(self) -> None:
        found: MeasureVoices = _voices(
            measures=[
                (
                    [
                        ("0", "1/2", "C", 5, True),
                        ("1", "1/2", "D", 5, True),
                        ("0", "4", "C", 4, False),
                    ],
                    [("1/2", "1/2", 0.0)],
                )
            ],
            beams=[Beam((0, 1))],
        )[0]

        self.assertEqual(found.notes, (1, 1, 2))
        self.assertEqual(found.rests, (1,))

    def test_a_measure_where_one_thing_sounds_at_a_time_is_one_voice_whatever_its_stems(
        self,
    ) -> None:
        found: MeasureVoices = _voices(
            measures=[
                (
                    [
                        ("0", "1/2", "D", 5, False),
                        ("1/2", "1/2", "E", 5, False),
                        ("1", "1", "E", 5, False),
                        ("7/2", "1/2", "G", 4, True),
                    ],
                    [("2", "3/2", 0.0)],
                )
            ],
            beams=[Beam((0, 1))],
        )[0]

        self.assertEqual(found.notes, (1, 1, 1, 1))
        self.assertEqual(found.rests, (1,))

    def test_a_tie_keeps_its_note_in_the_voice_though_the_stem_turns(self) -> None:
        # without the tie the last E4, stem down and as long as C4, would go on after C4
        found: MeasureVoices = _voices(
            measures=[
                (
                    [
                        ("2", "1/2", "G", 4, True),
                        ("5/2", "1/2", "E", 4, True),
                        ("3", "1", "E", 4, False),
                        ("0", "2", "A", 3, False),
                        ("2", "1", "C", 4, False),
                    ],
                    [],
                )
            ],
            beams=[Beam((0, 1))],
            curves=[Curve(1, 2)],
        )[0]

        self.assertEqual(found.notes, (1, 1, 1, 2, 2))
        self.assertFalse(found.doubtful)

    def test_a_note_past_the_end_of_the_measure_gets_no_voice(self) -> None:
        found: MeasureVoices = _voices(
            measures=[([("0", "2", "C", 5, True), ("3", "2", "D", 5, True)], [])]
        )[0]

        self.assertEqual(found.notes, (1, 0))

    def test_more_strands_at_once_than_a_staff_numbers_open_a_voice_past_its_room(self) -> None:
        # no ceiling: the fifth voice of the staff is numbered after both staves' room
        found: MeasureVoices = _voices(
            measures=[([("0", "4", step, 4, True) for step in "CDEFG"], [])]
        )[0]

        self.assertEqual(sorted(found.notes), [1, 2, 3, 4, 9])
        self.assertFalse(found.doubtful)


class RestTests(unittest.TestCase):
    def test_a_rest_goes_to_the_voice_silent_all_its_time(self) -> None:
        found: MeasureVoices = _voices(
            measures=[
                ([("0", "2", "E", 5, True), ("0", "4", "C", 4, False)], [("2", "2", 2.0)]),
            ]
        )[0]

        self.assertEqual(found.rests, (1,))

    def test_of_two_silent_voices_the_height_chooses(self) -> None:
        found: MeasureVoices = _voices(
            measures=[
                (
                    [("0", "1", "E", 5, True), ("0", "1", "C", 4, False)],
                    [("1", "3", -2.0), ("1", "3", 2.0)],
                ),
            ]
        )[0]

        self.assertEqual(found.rests, (2, 1))


class WeighingTests(unittest.TestCase):
    def test_equal_stems_go_by_the_nearer_pitch(self) -> None:
        found: MeasureVoices = _voices(
            measures=[
                (
                    [
                        ("0", "2", "G", 5, True),
                        ("0", "2", "C", 4, True),
                        ("2", "2", "D", 4, True),
                        ("2", "2", "A", 5, True),
                    ],
                    [],
                )
            ]
        )[0]

        self.assertEqual(found.notes, (1, 2, 2, 1))

    def test_a_note_a_step_away_with_the_same_stem_goes_on_in_its_voice(self) -> None:
        found: MeasureVoices = _voices(
            measures=[
                (
                    [
                        ("0", "1", "C", 3, False),
                        ("1", "1", "B", 2, False),
                        ("2", "2", "A", 2, False),
                        ("3", "1/2", "F", 3, True),
                        ("7/2", "1/2", "C", 4, True),
                    ],
                    [],
                )
            ],
            beams=[Beam((3, 4))],
            staff=1,
        )[0]

        self.assertEqual(found.notes, (6, 6, 6, 5, 5))


class EarlierTests(unittest.TestCase):
    def test_a_voice_goes_on_from_the_end_nearest_in_pitch_and_stem(self) -> None:
        links, notes, times = _page(
            measures=[([("0", "1", "F", 5, True), ("0", "2", "A", 4, False)], [])]
        )
        measure: MeasureInput = measure_inputs_of(
            links=links, notes=notes, times=times, lengths=[Fraction(4)]
        )[0]
        ends: list[VoiceEnd] = [
            VoiceEnd(pitch=67, length=Fraction(2), size=1, up=False, silent_from=Fraction(0)),
            VoiceEnd(pitch=76, length=Fraction(1), size=1, up=True, silent_from=Fraction(0)),
        ]

        best: Seating = seat(measure=measure, ends=ends)[0]

        # the strands start with the higher one: F5 goes on from E5, A4 from G4
        self.assertEqual([best.continued[voice] for voice in best.voice_of], [1, 0])

    def test_a_voice_silent_for_a_measure_keeps_its_end(self) -> None:
        ends: VoiceEnds = VoiceEnds()
        _voices(
            measures=[
                ([("0", "4", "E", 5, True), ("0", "4", "G", 4, False)], []),
                ([("0", "4", "E", 5, True)], []),
            ],
            ends=ends,
        )

        self.assertEqual(sorted(end.pitch for end in ends.ends), [67, 76])

    def test_a_tie_over_the_barline_keeps_the_voice_number(self) -> None:
        found: list[MeasureVoices] = _voices(
            measures=[
                ([("0", "4", "C", 5, True), ("0", "4", "E", 4, False)], []),
                ([("0", "4", "C", 5, False), ("0", "2", "G", 5, True)], []),
            ],
            curves=[Curve(0, 2)],
        )

        self.assertEqual(found[1].notes, (1, 2))


class BoundTests(unittest.TestCase):
    def test_a_beam_keeps_its_chords_in_one_voice_though_their_times_overlap(self) -> None:
        found: MeasureVoices = _voices(
            measures=[
                (
                    [
                        ("0", "1/2", "C", 5, True),
                        ("1/4", "1/2", "D", 5, True),
                        ("0", "4", "E", 4, False),
                    ],
                    [],
                )
            ],
            beams=[Beam((0, 1))],
        )[0]

        self.assertEqual(found.notes[0], found.notes[1])
        self.assertTrue(found.doubtful)


if __name__ == "__main__":
    unittest.main()
