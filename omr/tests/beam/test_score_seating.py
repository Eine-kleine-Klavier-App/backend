"""The beam's seating of voices on measures read from small MusicXML files."""

import unittest

from omr.beam.seating import Seating, VoiceEnds, seat, seat_measures
from omr.dataset.score_voices import ScoreMeasure
from tests.score_files import backup_xml, note_xml, read_measures


class ScoreSeatingTests(unittest.TestCase):
    def test_a_voice_may_go_over_to_the_other_staff(self) -> None:
        measure: ScoreMeasure = read_measures(
            parts=[
                [
                    note_xml(step="E", octave=5, duration=8)
                    + backup_xml(duration=8)
                    + note_xml(step="C", octave=3, duration=2, voice=5, staff=2)
                    + note_xml(step="E", octave=3, duration=2, voice=5, staff=2)
                    + note_xml(step="G", octave=3, duration=2, voice=5, staff=2)
                    + note_xml(step="C", octave=4, duration=2, voice=5, staff=1)
                ]
            ]
        )[0]
        truth: list[int | None] = [0 if voices == ["1:1"] else 1 for voices in measure.note_voices]

        kept: list[Seating] = seat(measure=measure.measure, ends=[], truth=truth)

        self.assertTrue(kept)
        voice_of_c4: int = kept[0].voice_of[measure.note_staves.index([0], 1)]
        self.assertEqual(voice_of_c4, kept[0].voice_of[measure.note_staves.index([1])])

    def test_a_beam_over_the_barline_keeps_its_notes_in_one_voice(self) -> None:
        measures: list[ScoreMeasure] = read_measures(
            parts=[
                [
                    note_xml(step="E", octave=5, duration=6)
                    + note_xml(step="C", octave=5, duration=1, beam="begin")
                    + note_xml(step="D", octave=5, duration=1, beam="continue"),
                    note_xml(step="E", octave=5, duration=1, beam="continue")
                    + note_xml(step="F", octave=5, duration=1, beam="end")
                    + note_xml(step="G", octave=4, duration=6, stem="down"),
                ]
            ]
        )
        self.assertEqual(measures[0].measure.bound_out, [frozenset(), frozenset({0, 1})])
        seated = seat_measures(measures=[own.measure for own in measures], ends=VoiceEnds())
        first, second = seated[0][2], seated[1][2]
        # the beam's strand in measure 2 is in the line of the beam's strand in measure 1
        beam_here: int = first[seated[0][0].voice_of[1]]
        beam_there: int = second[seated[1][0].voice_of[0]]
        self.assertEqual(beam_here, beam_there)
