"""The score assembled from the symbols of a hand-made page: two staves of 20 pixels a space,
joined by barlines."""

from collections.abc import Sequence
from dataclasses import replace
from fractions import Fraction

import numpy as np
import pytest

from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.source_score import build_source_score, spellable
from omr.read.staves import Staff
from omr.read.symbols import Blob, PageSymbols, PlacedSign
from piano_app.application.contracts.importing import ImportRefusedError, SourceScore
from piano_app.application.use_cases.score.import_score.builder import BuiltScore, ScoreBuilder
from piano_app.domain.score.document.services.mutation import build_compiler, build_engine

_UPPER: Staff = Staff(lines=(100.0, 120.0, 140.0, 160.0, 180.0), left=20, right=800)
_LOWER: Staff = Staff(lines=(260.0, 280.0, 300.0, 320.0, 340.0), left=20, right=800)


def _block(*, left: int, top: int, width: int, height: int) -> Blob:
    return Blob(left=left, top=top, mask=np.ones((height, width), dtype=bool))


def _sign(*, layer: Layer, kind: Kind, x: float, y: float) -> PlacedSign:
    return PlacedSign(layer=layer, kind=kind, box=(x - 10, y - 10, x + 10, y + 10))


def _page(*, heads: Sequence[PlacedSign], stems: Sequence[Blob] = ()) -> PageSymbols:
    return PageSymbols(
        shape=(400, 820),
        staves=[_UPPER, _LOWER],
        heads=heads,
        signs=[
            _sign(layer=Layer.TIME_SIGNATURE, kind=Kind.DIGIT_4, x=60, y=120),
            _sign(layer=Layer.TIME_SIGNATURE, kind=Kind.DIGIT_4, x=60, y=160),
        ],
        verticals=[
            # the line that opens the system and the barline
            _block(left=20, top=100, width=3, height=241),
            _block(left=790, top=100, width=3, height=241),
            *stems,
        ],
        beams=[],
        ledgers=[],
        dots=[],
    )


def _whole(*, x: float, y: float) -> PlacedSign:
    return _sign(layer=Layer.NOTEHEAD, kind=Kind.HEAD_WHOLE, x=x, y=y)


def test_a_whole_group_of_three_is_written_and_a_broken_one_is_not() -> None:
    third: Fraction = Fraction(1, 3)
    three: tuple[int, int] = (3, 2)
    whole: list[tuple[Fraction, Fraction, tuple[int, int] | None]] = [
        (n * third, (n + 1) * third, three) for n in range(3)
    ]

    assert spellable(elements=[*whole, (Fraction(1), Fraction(2), None)])
    assert not spellable(elements=whole[:2])
    assert not spellable(elements=[*whole, (Fraction(5, 3), Fraction(8, 3), None)])
    assert not spellable(elements=[(Fraction(0), Fraction(1, 16), None)])
    # triplet eighths with triplet 16ths right after them
    shorter: list[tuple[Fraction, Fraction, tuple[int, int] | None]] = [
        (1 + n * third / 2, 1 + (n + 1) * third / 2, three) for n in range(3)
    ]
    assert not spellable(elements=[*whole, *shorter])
    # a quarter and an eighth of a triplet, and five 16ths in the time of four
    assert spellable(elements=[(Fraction(0), 2 * third, three), (2 * third, Fraction(1), three)])
    fifth: Fraction = Fraction(1, 5)
    assert spellable(elements=[(n * fifth, (n + 1) * fifth, (5, 4)) for n in range(5)])


def test_a_measure_of_two_whole_notes() -> None:
    score: SourceScore = build_source_score(
        pages=[_page(heads=[_whole(x=200, y=160), _whole(x=200, y=300)])]
    )

    assert len(score.measures) == 1
    measure = score.measures[0]
    assert (measure.time.beats, measure.time.beat_type) == (4, 4)
    assert [(note.staff, note.voice, note.onset, note.duration) for note in measure.notes] == [
        (1, 1, Fraction(0), Fraction(4)),
        (2, 5, Fraction(0), Fraction(4)),
    ]
    assert [note.pitch.step for note in measure.notes if note.pitch] == ["G", "D"]
    assert [(clef.staff, clef.sign) for clef in measure.clefs] == [(1, "G"), (2, "F")]
    assert score.issues == ()


def test_a_short_first_measure_is_a_pickup() -> None:
    heads: list[PlacedSign] = [
        _sign(layer=Layer.NOTEHEAD, kind=Kind.HEAD_BLACK, x=200, y=y) for y in (160, 300)
    ]
    score: SourceScore = build_source_score(
        pages=[
            _page(
                heads=heads,
                stems=[
                    _block(left=211, top=90, width=3, height=70),
                    _block(left=211, top=230, width=3, height=70),
                ],
            )
        ]
    )

    measure = score.measures[0]
    assert measure.is_implicit
    assert measure.extent == Fraction(1)
    assert measure.number == "0"
    assert score.issues == ()


def test_a_note_past_the_barline_is_left_out_and_reported() -> None:
    score: SourceScore = build_source_score(
        pages=[
            _page(
                heads=[
                    _whole(x=200, y=160),
                    _whole(x=500, y=160),
                    _whole(x=200, y=300),
                ]
            )
        ]
    )

    assert len(score.measures[0].notes) == 2
    assert "A note does not fit into its measure and is left out." in [
        issue.message for issue in score.issues
    ]


def test_a_clef_after_all_the_notes_waits_for_the_next_measure() -> None:
    heads: list[PlacedSign] = [_whole(x=200, y=160), _whole(x=200, y=300)]
    page: PageSymbols = _page(heads=heads)
    # a bass clef on the upper staff, past its whole note and a note too long for the bar
    score: SourceScore = build_source_score(
        pages=[
            replace(
                page,
                heads=[*heads, _whole(x=400, y=160), _whole(x=600, y=160)],
                signs=[*page.signs, _sign(layer=Layer.CLEF, kind=Kind.CLEF_F, x=500, y=140)],
            )
        ]
    )

    assert all(clef.onset < 4 for clef in score.measures[0].clefs)


def test_the_builder_takes_what_is_assembled() -> None:
    score: SourceScore = build_source_score(
        pages=[_page(heads=[_whole(x=200, y=160), _whole(x=200, y=300)])]
    )

    built: BuiltScore = ScoreBuilder(engine=build_engine(), compiler=build_compiler()).build(
        source=score
    )

    assert len(built.document.measures) == 1
    assert built.issues == ()


def test_a_curve_between_two_notes_of_one_pitch_is_a_tie() -> None:
    heads: list[PlacedSign] = [_whole(x=200, y=160), _whole(x=200, y=300)]
    again: list[PlacedSign] = [_whole(x=500, y=160), _whole(x=500, y=300)]
    page: PageSymbols = _page(heads=[*heads, *again])
    score: SourceScore = build_source_score(
        pages=[
            replace(
                page,
                # a barline between the two pairs, and a curve under the upper notes
                verticals=[*page.verticals, _block(left=350, top=100, width=3, height=241)],
                curves=[_block(left=215, top=172, width=270, height=4)],
            )
        ]
    )

    first, second = score.measures
    assert [note.tie_start for note in first.notes] == [True, False]
    assert [note.tie_stop for note in second.notes] == [True, False]
    assert first.slurs + second.slurs == ()


def test_a_head_found_twice_is_written_once() -> None:
    score: SourceScore = build_source_score(
        pages=[
            _page(
                heads=[
                    _whole(x=200, y=160),
                    _whole(x=204, y=160),
                    _whole(x=200, y=300),
                ]
            )
        ]
    )

    assert len(score.measures[0].notes) == 2


def test_pages_with_no_measure_are_refused() -> None:
    with pytest.raises(ImportRefusedError):
        build_source_score(pages=[])
