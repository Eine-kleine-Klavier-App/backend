"""The features that look back over a voice and the piece."""

import unittest
from dataclasses import replace
from fractions import Fraction

from omr.beam.seating import (
    SeatedMeasure,
    Seating,
    VoiceEnds,
    seat,
    seat_measures,
    staff_steps,
)
from omr.beam.voice_model import NO_HABITS, Habits, step_features
from omr.read.voices.held import History, VoiceEnd, end_of
from omr.read.voices.measure_voices import voice_count
from omr.read.voices.strands import Chord, MeasureInput, Strand, input_of_measure


def _strand(
    *, start: str, end: str, pitch: float, staff: int = 0, up: bool | None = True
) -> Strand:
    strand: Strand = Strand(staff=staff, up=up)
    strand.chords.append(
        Chord(start=Fraction(start), end=Fraction(end), pitch=pitch, size=1, low=pitch, high=pitch)
    )
    strand.notes.append(0)
    return strand


def _end(*, pitch: float, notes: int = 8, leaps: float = 16.0, steps: int = 8) -> VoiceEnd:
    return VoiceEnd(
        pitch=pitch,
        length=Fraction(1),
        size=1,
        up=True,
        silent_from=Fraction(0),
        notes=notes,
        leaps=leaps,
        steps=steps,
        recent=((Fraction(-2), 76.0), (Fraction(-1), 76.0)),
    )


def _features(*, strand: Strand, last: VoiceEnd, habits: Habits = NO_HABITS) -> list[float]:
    return step_features(
        strand=strand,
        last=last,
        afresh=False,
        fresh=0.0,
        against=[],
        length=Fraction(4),
        apart=0,
        history=History(),
        habits=habits,
    )


class HistoryTests(unittest.TestCase):
    def test_the_distance_from_the_recent_register_counts(self) -> None:
        # the voice lay on E5 over its last measure; the strand starts on E4
        found: list[float] = _features(
            strand=_strand(start="0", end="1", pitch=64), last=_end(pitch=76)
        )
        self.assertEqual(found[14], 1.0)

    def test_a_leap_weighs_by_how_far_the_voice_has_grown(self) -> None:
        strand: Strand = _strand(start="0", end="1", pitch=64)
        self.assertEqual(_features(strand=strand, last=_end(pitch=76, notes=2))[16], 0.25)
        self.assertEqual(_features(strand=strand, last=_end(pitch=76, notes=8))[16], 1.0)

    def test_a_leap_is_weighed_against_the_voice_s_usual_one(self) -> None:
        strand: Strand = _strand(start="0", end="1", pitch=64)
        # a voice that leapt an octave 64 times: its usual leap is pulled from 3 to 11 semitones
        leaper: VoiceEnd = _end(pitch=76, leaps=768.0, steps=64)
        # a voice that went by semitones: the octave goes 10 semitones past its usual 2
        stepper: VoiceEnd = _end(pitch=76, leaps=8.0, steps=8)
        self.assertAlmostEqual(_features(strand=strand, last=leaper)[19], 1 / 12)
        self.assertAlmostEqual(_features(strand=strand, last=stepper)[19], 10 / 12)

    def test_a_voice_s_own_staff_habit_is_held_to_more_firmly_as_it_forms(self) -> None:
        over: Strand = _strand(start="0", end="1", pitch=74, staff=1)
        young: VoiceEnd = replace(_end(pitch=76, notes=2), goes=1)
        settled: VoiceEnd = replace(_end(pitch=76), goes=40)
        wanderer: VoiceEnd = replace(_end(pitch=76), goes=40, changes=36)
        # the voice's share of changes against the usual 0.01, pulled toward it by 8 steps
        self.assertAlmostEqual(
            _features(strand=over, last=young)[24], (1 - (0.08 / 9) / 0.01) * 0.25
        )
        self.assertAlmostEqual(_features(strand=over, last=settled)[24], 1 - (0.08 / 48) / 0.01)
        # a voice that changes staff more often than usual pays nothing more
        self.assertEqual(_features(strand=over, last=wanderer)[24], 0.0)

    def test_a_voice_s_own_stem_habit_is_held_to_more_firmly_as_it_forms(self) -> None:
        down: Strand = _strand(start="0", end="1", pitch=74, up=False)
        young: VoiceEnd = replace(_end(pitch=76, notes=2), stemmed=1)
        settled: VoiceEnd = replace(_end(pitch=76), stemmed=40)
        turner: VoiceEnd = replace(_end(pitch=76), stemmed=40, turns=30)
        self.assertAlmostEqual(_features(strand=down, last=young)[25], (1 - 0.8 / 9) * 0.25)
        self.assertAlmostEqual(_features(strand=down, last=settled)[25], 1 - 0.8 / 48)
        self.assertAlmostEqual(_features(strand=down, last=turner)[25], 1 - 30.8 / 48)

    def test_the_piece_s_staff_habit_is_held_to_more_firmly_as_it_forms(self) -> None:
        over: Strand = _strand(start="0", end="1", pitch=74, staff=1)
        last: VoiceEnd = _end(pitch=76)
        self.assertEqual(_features(strand=over, last=last, habits=Habits())[20], 0.0)
        self.assertAlmostEqual(
            _features(strand=over, last=last, habits=Habits(goings=40))[20], 1 - (0.08 / 48) / 0.01
        )
        self.assertEqual(
            _features(strand=over, last=last, habits=Habits(goings=40, crossings=4))[20], 0.0
        )

    def test_a_voice_counts_its_staff_changes_and_stem_turns(self) -> None:
        last: VoiceEnd = end_of(strand=_strand(start="0", end="1", pitch=76), before=None)
        after: VoiceEnd = end_of(
            strand=_strand(start="1", end="2", pitch=60, staff=1, up=False), before=last
        )
        self.assertEqual((after.goes, after.changes, after.stemmed, after.turns), (1, 1, 1, 1))
        stemless: VoiceEnd = end_of(
            strand=_strand(start="2", end="3", pitch=60, staff=1, up=None), before=after
        )
        self.assertEqual(
            (stemless.goes, stemless.changes, stemless.stemmed, stemless.turns), (2, 1, 1, 1)
        )


class MeasureTests(unittest.TestCase):
    def _measure(self, *, strands: list[Strand], slurs: list[tuple[int, int]]) -> MeasureInput:
        return MeasureInput(
            strands=strands,
            rests=[],
            ties=[],
            ties_out=[frozenset() for _ in strands],
            length=Fraction(4),
            slurs=slurs,
            slurs_out=[frozenset() for _ in strands],
            bound_out=[frozenset() for _ in strands],
        )

    def test_a_phrasing_slur_between_two_voices_counts(self) -> None:
        measure: MeasureInput = self._measure(
            strands=[
                _strand(start="0", end="2", pitch=72, staff=0),
                _strand(start="2", end="4", pitch=60, staff=1, up=False),
            ],
            slurs=[(0, 1)],
        )
        found: list[Seating] = seat(measure=measure, ends=[])
        apart: dict[bool, float] = {
            seating.voice_of[0] != seating.voice_of[1]: seating.features[15] for seating in found
        }
        self.assertEqual(apart, {True: 1.0, False: 0.0})

    def test_a_staff_with_no_voice_filled_to_the_end_counts(self) -> None:
        half: Seating = seat(
            measure=self._measure(strands=[_strand(start="0", end="1", pitch=72)], slurs=[]),
            ends=[],
        )[0]
        whole: Seating = seat(
            measure=self._measure(strands=[_strand(start="0", end="4", pitch=72)], slurs=[]),
            ends=[],
        )[0]
        self.assertEqual((half.features[18], whole.features[18]), (1.0, 0.0))

    def test_stemless_notes_that_start_together_may_join_or_part(self) -> None:
        measure: MeasureInput = self._measure(
            strands=[
                _strand(start="0", end="4", pitch=72, up=None),
                _strand(start="0", end="4", pitch=63, up=None),
            ],
            slurs=[],
        )
        found: list[Seating] = seat(measure=measure, ends=[])
        joined: list[Seating] = [one for one in found if one.voice_of[0] == one.voice_of[1]]
        parted: list[Seating] = [one for one in found if one.voice_of[0] != one.voice_of[1]]
        self.assertTrue(joined and parted)
        self.assertEqual(joined[0].features[22], 0.75)

    def test_a_stemless_chord_over_both_staves_is_allowed_at_a_cost(self) -> None:
        measure: MeasureInput = self._measure(
            strands=[
                _strand(start="0", end="4", pitch=60, staff=0, up=None),
                _strand(start="0", end="4", pitch=55, staff=1, up=None),
            ],
            slurs=[],
        )
        joined: list[Seating] = [
            one for one in seat(measure=measure, ends=[]) if one.voice_of[0] == one.voice_of[1]
        ]
        self.assertEqual(joined[0].features[23], 1.0)

    def test_the_fewest_voices_count_a_staff_s_joinable_stemless_notes_as_one(self) -> None:
        upper: list[Strand] = [_strand(start="0", end="4", pitch=p, up=None) for p in (72, 76)]
        lower: Strand = _strand(start="0", end="4", pitch=48, staff=1, up=None)
        stemmed: Strand = _strand(start="1", end="2", pitch=67)
        self.assertEqual(voice_count(strands=upper), 1)
        self.assertEqual(voice_count(strands=[*upper, lower]), 2)
        self.assertEqual(voice_count(strands=[*upper, lower, stemmed]), 3)

    def test_a_voice_beyond_the_fewest_the_measure_needs_costs(self) -> None:
        # one thing sounds at a time, yet the file's grouping (kept here) has two voices
        strands: list[Strand] = [
            _strand(start="0", end="2", pitch=72),
            _strand(start="2", end="4", pitch=48, up=False),
        ]
        measure: MeasureInput = self._measure(strands=strands, slurs=[])
        apart: Seating = seat(measure=measure, ends=[], truth=[0, 1])[0]
        together: Seating = seat(measure=measure, ends=[], truth=[0, 0])[0]
        self.assertEqual(apart.features[26], 1.0)
        self.assertEqual(together.features[26], 0.0)


class ShortLeapTests(unittest.TestCase):
    def test_a_leap_between_short_notes_weighs_more_than_between_long_ones(self) -> None:
        short: Strand = _strand(start="0", end="1/4", pitch=64)
        long: Strand = _strand(start="0", end="2", pitch=64)
        sixteenth: VoiceEnd = VoiceEnd(
            pitch=76, length=Fraction(1, 4), size=1, up=True, silent_from=Fraction(0)
        )
        half: VoiceEnd = VoiceEnd(
            pitch=76, length=Fraction(2), size=1, up=True, silent_from=Fraction(0)
        )
        self.assertEqual(_features(strand=short, last=sixteenth)[21], 1.0)
        self.assertEqual(_features(strand=long, last=half)[21], 0.125)

    def test_a_tied_stemless_chord_goes_on_whole_into_the_next_measure(self) -> None:
        def whole(pitch: float, note: int) -> Strand:
            strand: Strand = _strand(start="0", end="4", pitch=pitch, up=None)
            strand.notes[0] = note
            return strand

        first: MeasureInput = input_of_measure(
            strands=[whole(64, 0), whole(60, 1)],
            starts=[Fraction(0), Fraction(0)],
            rests=[],
            ties=[],
            ties_out=[(0, 0), (1, 1)],
            length=Fraction(4),
        )
        second: MeasureInput = input_of_measure(
            strands=[whole(64, 0), whole(60, 1)],
            starts=[Fraction(0), Fraction(0)],
            rests=[],
            ties=[],
            ties_out=[],
            length=Fraction(4),
        )
        seated: list[SeatedMeasure] = seat_measures(measures=[first, second], ends=VoiceEnds())
        self.assertEqual(seated[1][0].voice_of, [0, 0])
        self.assertEqual(seated[1][0].broken, 0)

    def test_the_piece_habit_counts_every_step_of_a_voice(self) -> None:
        # a voice going on from the upper staff into a strand on the lower one and back
        strands: list[Strand] = [
            _strand(start="0", end="1", pitch=55, staff=1),
            _strand(start="1", end="2", pitch=67),
        ]
        measure: MeasureInput = MeasureTests._measure(MeasureTests(), strands=strands, slurs=[])
        seating: Seating = Seating(
            voice_of=[0, 0], lasts=[], current=[], before=[], continued=[0], features=[]
        )
        self.assertEqual(
            staff_steps(measure=measure, seating=seating, ends=[_end(pitch=67)]), (2, 2)
        )

    def test_the_wait_grows_with_the_log_of_the_silent_measures(self) -> None:
        strand: Strand = _strand(start="0", end="1", pitch=76)
        one: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(-4))
        three: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(-12))
        self.assertAlmostEqual(_features(strand=strand, last=one)[7], 1.0)
        self.assertAlmostEqual(_features(strand=strand, last=three)[7], 2.0)

    def test_a_voice_that_seldom_falls_silent_pays_more_for_waiting(self) -> None:
        strand: Strand = _strand(start="0", end="1", pitch=76)
        steady: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(-4), goes=40)
        breathing: VoiceEnd = replace(steady, returns=10)
        self.assertAlmostEqual(_features(strand=strand, last=steady)[27], 1 - (0.08 / 48) / 0.01)
        self.assertEqual(_features(strand=strand, last=breathing)[27], 0.0)

    def test_a_voice_comes_back_after_a_measure_of_silence(self) -> None:
        before: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(-4))
        after: VoiceEnd = end_of(
            strand=_strand(start="0", end="1", pitch=76), before=before, returned=True
        )
        self.assertEqual(after.returns, 1)

    def test_a_voice_begun_afresh_costs_only_beside_an_end_silent_lately(self) -> None:
        strands: list[Strand] = [_strand(start="0", end="4", pitch=40)]
        measure: MeasureInput = MeasureTests._measure(MeasureTests(), strands=strands, slurs=[])
        lately: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(-4))
        long_ago: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(-16))
        for end, cost in ((lately, 1.0), (long_ago, 0.0)):
            fresh: list[Seating] = [
                found for found in seat(measure=measure, ends=[end]) if found.continued == [None]
            ]
            self.assertEqual(fresh[0].features[9], cost)

    def test_a_voice_begun_afresh_costs_the_more_the_later_an_end_fell_silent(self) -> None:
        strands: list[Strand] = [_strand(start="0", end="4", pitch=40)]
        measure: MeasureInput = MeasureTests._measure(MeasureTests(), strands=strands, slurs=[])
        for silent_from, fresh in (("0", 1.0), ("-4", 0.5), ("-12", 0.25)):
            end: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(silent_from))
            found: list[Seating] = seat(measure=measure, ends=[end])
            begun: Seating = next(seating for seating in found if seating.continued == [None])
            self.assertEqual((begun.features[29], begun.features[30]), (1.0, fresh))
            # the voice that goes on from the end begins nothing
            going: Seating = next(seating for seating in found if seating.continued == [0])
            self.assertEqual((going.features[29], going.features[30]), (0.0, 0.0))

    def test_a_chord_counts_the_notes_and_the_span_it_gains_against_another_voice(self) -> None:
        chord: Strand = Strand(staff=0, up=True)
        chord.chords.append(
            Chord(start=Fraction(0), end=Fraction(1), pitch=64, size=3, low=60, high=67)
        )
        chord.notes.extend([0, 1, 2])
        last: VoiceEnd = replace(_end(pitch=72), low=72, high=72)
        found: list[float] = _features(strand=chord, last=last)
        self.assertEqual(found[3], 2.0)
        self.assertAlmostEqual(found[28], 7 / 12)

    def test_several_paths_seat_every_measure_once(self) -> None:
        measures: list[MeasureInput] = [
            MeasureTests._measure(
                MeasureTests(),
                strands=[
                    _strand(start="0", end="2", pitch=72),
                    _strand(start="0", end="2", pitch=48, staff=1, up=False),
                ],
                slurs=[],
            )
            for _ in range(4)
        ]
        one: list[SeatedMeasure] = seat_measures(measures=measures, ends=VoiceEnds())
        four: list[SeatedMeasure] = seat_measures(
            measures=measures, ends=VoiceEnds(), paths=4, lag=1
        )
        self.assertEqual(len(four), 4)
        self.assertEqual([seated[2] for seated in four], [seated[2] for seated in one])

    def test_a_strand_that_starts_before_the_voice_falls_silent_waits_nothing(self) -> None:
        strand: Strand = _strand(start="0", end="1", pitch=76)
        overlapping: VoiceEnd = replace(_end(pitch=76), silent_from=Fraction(4))
        self.assertEqual(_features(strand=strand, last=overlapping)[7], 0.0)
