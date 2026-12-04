"""The voices of one measure once they are found: how many it needs, its rests, the gaps no
printed rest fills and the numbers MusicXML writes them as."""

from collections.abc import Sequence
from fractions import Fraction

from omr.read.voices.measure_voices import numbers_of, place_rests, unseen_rests, voice_count
from omr.read.voices.strands import MeasureInput, Strand
from tests.read.voices.build import one_chord


def _measure(
    *, strands: Sequence[Strand], rests: Sequence[tuple[int, int, int, int, float]] = ()
) -> MeasureInput:
    """A measure of 4/4; each rest as (number, staff, start, end, height)."""
    return MeasureInput(
        strands=list(strands),
        rests=[
            (number, staff, Fraction(start), Fraction(end), height)
            for number, staff, start, end, height in rests
        ],
        ties=[],
        ties_out=[frozenset()] * len(strands),
        length=Fraction(4),
        slurs=[],
        slurs_out=[frozenset()] * len(strands),
        bound_out=[frozenset()] * len(strands),
    )


def test_strands_sounding_together_need_a_voice_each() -> None:
    assert (
        voice_count(
            strands=[
                one_chord(note=0, start=0, end=4, pitch=72, up=True),
                one_chord(note=1, start=0, end=4, pitch=60, up=False),
            ]
        )
        == 2
    )


def test_strands_one_after_another_need_one_voice() -> None:
    assert (
        voice_count(
            strands=[
                one_chord(note=0, start=0, end=2, pitch=72, up=True),
                one_chord(note=1, start=2, end=4, pitch=60, up=True),
            ]
        )
        == 1
    )


def test_stemless_notes_that_start_and_end_together_count_as_one() -> None:
    assert (
        voice_count(
            strands=[
                one_chord(note=0, start=0, end=4, pitch=72, up=None),
                one_chord(note=1, start=0, end=4, pitch=60, up=None),
            ]
        )
        == 1
    )


def test_a_rest_goes_to_the_silent_voice_on_its_side_of_the_middle_line() -> None:
    upper: Strand = one_chord(note=0, start=0, end=2, pitch=72, up=True)
    lower: Strand = one_chord(note=1, start=0, end=2, pitch=60, up=False)

    above: list[int]
    above, _ = place_rests(
        measure=_measure(strands=[upper, lower], rests=[(0, 0, 2, 4, 1.0)]), voice_of=[0, 1]
    )
    below: list[int]
    below, _ = place_rests(
        measure=_measure(strands=[upper, lower], rests=[(0, 0, 2, 4, -1.0)]), voice_of=[0, 1]
    )

    assert above == [0]
    assert below == [1]


def test_a_rest_with_no_silent_voice_gets_a_voice_of_its_own() -> None:
    placed: list[int]
    homeless: int
    placed, homeless = place_rests(
        measure=_measure(
            strands=[one_chord(note=0, start=0, end=4, pitch=72, up=True)],
            rests=[(0, 0, 0, 2, -1.0)],
        ),
        voice_of=[0],
    )

    assert placed == [1]
    assert homeless == 1


def test_a_voice_that_stops_short_leaves_a_gap() -> None:
    measure: MeasureInput = _measure(strands=[one_chord(note=0, start=0, end=2, pitch=72, up=True)])

    assert unseen_rests(measure=measure, voice_of=[0], rest_voice=[]) == (1, 1)


def test_a_printed_rest_fills_the_gap() -> None:
    measure: MeasureInput = _measure(
        strands=[one_chord(note=0, start=0, end=2, pitch=72, up=True)],
        rests=[(0, 0, 2, 4, 0.0)],
    )

    assert unseen_rests(measure=measure, voice_of=[0], rest_voice=[0]) == (0, 0)


def test_voices_are_numbered_from_1_above_and_from_5_below_the_higher_first() -> None:
    measure: MeasureInput = _measure(
        strands=[
            one_chord(note=0, start=0, end=4, pitch=60, up=False),
            one_chord(note=1, start=0, end=4, pitch=72, up=True),
            one_chord(note=2, start=0, end=4, pitch=48, up=True, staff=1),
        ]
    )

    assert numbers_of(measure=measure, voice_of=[0, 1, 2], rest_voice=[]) == [2, 1, 5]


def test_a_voice_of_rests_alone_comes_after_the_voices_of_notes() -> None:
    measure: MeasureInput = _measure(
        strands=[one_chord(note=0, start=0, end=4, pitch=72, up=True)],
        rests=[(0, 0, 0, 4, 1.0)],
    )

    assert numbers_of(measure=measure, voice_of=[0], rest_voice=[1]) == [1, 2]
