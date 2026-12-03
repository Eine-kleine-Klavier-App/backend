"""Links on small hand-made pages: one staff with lines 20 pixels apart."""

from collections.abc import Sequence

import numpy as np

from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.rules.links import Beam, Links, OctaveLine, link_page
from omr.read.staves import Staff
from omr.read.symbols import Blob, PageSymbols, PlacedSign

_STAFF: Staff = Staff(lines=(100.0, 120.0, 140.0, 160.0, 180.0), left=0, right=600)


def _block(*, left: int, top: int, width: int, height: int) -> Blob:
    return Blob(left=left, top=top, mask=np.ones((height, width), dtype=bool))


def _head(
    *,
    x: float,
    y: float,
    kind: Kind = Kind.HEAD_BLACK,
    names: tuple[tuple[Kind, float], ...] = (),
) -> PlacedSign:
    return PlacedSign(
        layer=Layer.NOTEHEAD, kind=kind, box=(x - 12, y - 10, x + 12, y + 10), names=names
    )


def _stem_up(*, head_x: float, head_y: float) -> Blob:
    return _block(left=round(head_x) + 11, top=round(head_y) - 70, width=3, height=70)


def _stem_down(*, head_x: float, head_y: float) -> Blob:
    return _block(left=round(head_x) - 14, top=round(head_y), width=3, height=70)


def _two_notes(*, x: float) -> tuple[list[PlacedSign], list[Blob]]:
    """Two heads 100 apart with their stems up."""
    heads: list[PlacedSign] = [_head(x=x, y=160), _head(x=x + 100, y=160)]
    stems: list[Blob] = [_stem_up(head_x=x, head_y=160), _stem_up(head_x=x + 100, head_y=160)]
    return heads, stems


def _link(
    *,
    heads: Sequence[PlacedSign],
    signs: Sequence[PlacedSign] = (),
    verticals: Sequence[Blob] = (),
    beams: Sequence[Blob] = (),
    ledgers: Sequence[Blob] = (),
    dots: Sequence[Blob] = (),
    curves: Sequence[Blob] = (),
    octave_strokes: Sequence[Blob] = (),
) -> Links:
    return link_page(
        symbols=PageSymbols(
            shape=(300, 600),
            staves=[_STAFF],
            heads=heads,
            signs=signs,
            verticals=verticals,
            beams=beams,
            ledgers=ledgers,
            dots=dots,
            curves=curves,
            octave_strokes=octave_strokes,
        )
    )


def test_a_head_takes_the_stem_beside_it() -> None:
    links: Links = _link(heads=[_head(x=200, y=160)], verticals=[_stem_up(head_x=200, head_y=160)])

    assert links.heads[0].stems == (0,)
    assert links.stems[0].up
    assert links.stems[0].level == 0
    assert list(links.lines) == []
    assert list(links.doubts) == []


def test_a_vertical_line_with_no_head_stays_a_line() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=160)],
        verticals=[
            _stem_up(head_x=200, head_y=160),
            _block(left=400, top=100, width=3, height=81),
        ],
    )

    assert len(links.stems) == 1
    assert [line.left for line in links.lines] == [400]


def test_a_black_head_with_no_stem_is_doubted() -> None:
    links: Links = _link(heads=[_head(x=200, y=160)])

    assert [doubt.reason for doubt in links.doubts] == ["a head that needs a stem has none"]


def test_a_whole_head_needs_no_stem() -> None:
    links: Links = _link(heads=[_head(x=200, y=160, kind=Kind.HEAD_WHOLE)])

    assert list(links.doubts) == []


def test_a_beam_joins_its_stems_and_gives_them_a_level() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=160), _head(x=300, y=160)],
        verticals=[_stem_up(head_x=200, head_y=160), _stem_up(head_x=300, head_y=160)],
        beams=[_block(left=212, top=90, width=102, height=10)],
    )

    assert [stem.level for stem in links.stems] == [1, 1]
    assert list(links.beams) == [Beam(stems=(0, 1))]


def test_two_strokes_make_one_group_of_level_two() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=160), _head(x=300, y=160)],
        verticals=[_stem_up(head_x=200, head_y=160), _stem_up(head_x=300, head_y=160)],
        beams=[
            _block(left=212, top=90, width=102, height=10),
            _block(left=212, top=105, width=102, height=10),
        ],
    )

    assert [stem.level for stem in links.stems] == [2, 2]
    assert list(links.beams) == [Beam(stems=(0, 1))]


def test_separate_strokes_make_separate_groups() -> None:
    first_heads, first_stems = _two_notes(x=100)
    second_heads, second_stems = _two_notes(x=300)
    links: Links = _link(
        heads=first_heads + second_heads,
        verticals=first_stems + second_stems,
        beams=[
            _block(left=112, top=90, width=102, height=10),
            _block(left=312, top=90, width=102, height=10),
        ],
    )

    assert list(links.beams) == [Beam(stems=(0, 1)), Beam(stems=(2, 3))]


def test_strokes_that_share_one_stem_make_one_group() -> None:
    heads, stems = _two_notes(x=100)
    links: Links = _link(
        heads=[*heads, _head(x=300, y=160)],
        verticals=[*stems, _stem_up(head_x=300, head_y=160)],
        beams=[
            _block(left=112, top=90, width=102, height=10),
            _block(left=212, top=105, width=102, height=10),
        ],
    )

    assert list(links.beams) == [Beam(stems=(0, 1, 2))]


def test_a_stroke_on_one_stem_is_no_group() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=160)],
        verticals=[_stem_up(head_x=200, head_y=160)],
        beams=[_block(left=212, top=90, width=30, height=10)],
    )

    assert links.stems[0].level == 1
    assert list(links.beams) == []
    assert list(links.doubts) == []


def test_a_beam_under_stems_that_point_down() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=120), _head(x=300, y=120)],
        verticals=[_stem_down(head_x=200, head_y=120), _stem_down(head_x=300, head_y=120)],
        beams=[_block(left=186, top=181, width=102, height=10)],
    )

    assert [stem.up for stem in links.stems] == [False, False]
    assert list(links.beams) == [Beam(stems=(0, 1))]


def test_a_flagged_stem_stays_out_of_a_beam_and_is_doubted() -> None:
    heads, stems = _two_notes(x=200)
    links: Links = _link(
        heads=heads,
        signs=[PlacedSign(layer=Layer.FLAG, kind=Kind.FLAG_8TH, box=(213, 90, 230, 130))],
        verticals=stems,
        beams=[_block(left=212, top=90, width=102, height=10)],
    )

    assert list(links.beams) == []
    assert [doubt.reason for doubt in links.doubts] == ["a stem with both a flag and a beam"]


def test_a_head_may_have_a_stem_to_each_side() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=140)],
        verticals=[_stem_up(head_x=200, head_y=140), _stem_down(head_x=200, head_y=140)],
    )

    assert len(links.heads[0].stems) == 2


def test_the_curves_of_a_chord_go_to_different_heads() -> None:
    heads: list[PlacedSign] = [
        _head(x=x, y=y, kind=Kind.HEAD_WHOLE) for x in (100, 300) for y in (140, 150)
    ]
    links: Links = _link(
        heads=heads,
        curves=[
            _block(left=108, top=128, width=184, height=4),
            _block(left=108, top=160, width=184, height=4),
        ],
    )

    assert {(curve.first, curve.second) for curve in links.curves} == {(0, 2), (1, 3)}


def test_a_figure_with_dashes_over_a_staff_raises_it() -> None:
    figure: PlacedSign = PlacedSign(
        layer=Layer.OCTAVE_LINE, kind=Kind.OCTAVE_8, box=(90, 60, 105, 80)
    )
    links: Links = _link(
        heads=[],
        signs=[figure],
        octave_strokes=[_block(left=x, top=68, width=12, height=3) for x in (115, 135, 155)],
    )

    assert list(links.octaves) == [OctaveLine(staff=0, left=90, right=167, octaves=1)]


def test_dashes_along_the_foot_of_the_figure_lower_the_staff_above() -> None:
    figure: PlacedSign = PlacedSign(
        layer=Layer.OCTAVE_LINE, kind=Kind.OCTAVE_8, box=(90, 200, 105, 220)
    )
    links: Links = _link(
        heads=[],
        signs=[figure],
        octave_strokes=[_block(left=x, top=216, width=12, height=3) for x in (115, 135, 155)],
    )

    assert list(links.octaves) == [OctaveLine(staff=0, left=90, right=167, octaves=-1)]


def test_a_figure_with_no_line_is_none() -> None:
    figure: PlacedSign = PlacedSign(
        layer=Layer.OCTAVE_LINE, kind=Kind.OCTAVE_8, box=(90, 60, 105, 80)
    )
    links: Links = _link(heads=[], signs=[figure])

    assert list(links.octaves) == []


def test_a_head_off_the_staff_with_no_ledger_line_is_no_note() -> None:
    links: Links = _link(heads=[_head(x=200, y=60)])

    assert list(links.heads) == []


def test_one_painted_ledger_line_is_enough() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=60)], ledgers=[_block(left=185, top=79, width=30, height=3)]
    )

    assert [head.staff for head in links.heads] == [0]


_HALF_OR_WHOLE: tuple[tuple[Kind, float], ...] = ((Kind.HEAD_HALF, 0.77), (Kind.HEAD_WHOLE, 0.23))


def test_a_half_head_without_a_stem_is_whole() -> None:
    links: Links = _link(heads=[_head(x=200, y=160, kind=Kind.HEAD_HALF, names=_HALF_OR_WHOLE)])

    assert links.heads[0].kind is Kind.HEAD_WHOLE
    assert [doubt.reason for doubt in links.doubts] == ["a head was read as its second likely name"]


def test_an_unlikely_second_name_is_not_taken() -> None:
    names: tuple[tuple[Kind, float], ...] = ((Kind.HEAD_HALF, 0.98), (Kind.HEAD_WHOLE, 0.02))
    links: Links = _link(heads=[_head(x=200, y=160, kind=Kind.HEAD_HALF, names=names)])

    assert links.heads[0].kind is Kind.HEAD_HALF
    assert [doubt.reason for doubt in links.doubts] == ["a head that needs a stem has none"]


def test_a_half_head_with_its_stem_stays_half() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=160, kind=Kind.HEAD_HALF, names=_HALF_OR_WHOLE)],
        verticals=[_stem_up(head_x=200, head_y=160)],
    )

    assert links.heads[0].kind is Kind.HEAD_HALF
    assert list(links.doubts) == []


def test_a_whole_head_with_a_stem_is_the_likely_stemmed_one() -> None:
    names: tuple[tuple[Kind, float], ...] = ((Kind.HEAD_WHOLE, 0.6), (Kind.HEAD_HALF, 0.4))
    links: Links = _link(
        heads=[_head(x=200, y=160, kind=Kind.HEAD_WHOLE, names=names)],
        verticals=[_stem_up(head_x=200, head_y=160)],
    )

    assert links.heads[0].kind is Kind.HEAD_HALF
    assert links.heads[0].stems == (0,)


def test_a_half_head_under_a_beam_is_black() -> None:
    names: tuple[tuple[Kind, float], ...] = ((Kind.HEAD_HALF, 0.66), (Kind.HEAD_BLACK, 0.34))
    heads, stems = _two_notes(x=200)
    links: Links = _link(
        heads=[_head(x=200, y=160, kind=Kind.HEAD_HALF, names=names), heads[1]],
        verticals=stems,
        # over the tips of both stems
        beams=[_block(left=211, top=90, width=103, height=8)],
    )

    assert links.heads[0].kind is Kind.HEAD_BLACK


def test_a_number_beyond_the_tips_of_a_beam_counts_its_stems() -> None:
    heads, stems = _two_notes(x=200)
    figure: PlacedSign = PlacedSign(layer=Layer.TUPLET, kind=Kind.DIGIT_3, box=(255, 60, 265, 76))
    far: PlacedSign = PlacedSign(layer=Layer.TUPLET, kind=Kind.DIGIT_2, box=(255, 0, 265, 16))
    links: Links = _link(
        heads=heads,
        signs=[figure, far],
        verticals=stems,
        beams=[_block(left=211, top=90, width=103, height=8)],
    )

    assert sorted((tuplet.number, tuplet.stems) for tuplet in links.tuplets) == [
        (2, ()),
        (3, (0, 1)),
    ]


def test_a_number_on_the_side_of_the_heads_counts_no_beam() -> None:
    heads, stems = _two_notes(x=200)
    figure: PlacedSign = PlacedSign(layer=Layer.TUPLET, kind=Kind.DIGIT_3, box=(255, 112, 265, 128))
    links: Links = _link(
        heads=heads,
        signs=[figure],
        verticals=stems,
        beams=[_block(left=211, top=90, width=103, height=8)],
    )

    assert [tuplet.stems for tuplet in links.tuplets] == [()]


def test_a_number_off_the_middle_of_the_stems_counts_no_beam() -> None:
    heads, stems = _two_notes(x=200)
    # beyond the tips but over the first stem, as a fingering may stand
    figure: PlacedSign = PlacedSign(layer=Layer.TUPLET, kind=Kind.DIGIT_3, box=(207, 60, 217, 76))
    links: Links = _link(
        heads=heads,
        signs=[figure],
        verticals=stems,
        beams=[_block(left=211, top=90, width=103, height=8)],
    )

    assert [tuplet.stems for tuplet in links.tuplets] == [()]


def test_a_rest_by_a_beam_is_of_its_staff_though_another_is_nearer() -> None:
    upper: Staff = Staff(lines=(40.0, 60.0, 80.0, 100.0, 120.0), left=0, right=600)
    lower: Staff = Staff(lines=(300.0, 320.0, 340.0, 360.0, 380.0), left=0, right=600)
    # under the beam of the upper staff, and one by no beam at the same height
    rests: list[PlacedSign] = [
        PlacedSign(layer=Layer.REST, kind=Kind.REST_16TH, box=(x, 215, x + 16, 245))
        for x in (230, 450)
    ]
    links: Links = link_page(
        symbols=PageSymbols(
            shape=(400, 600),
            staves=[upper, lower],
            heads=[_head(x=200, y=120), _head(x=300, y=120)],
            signs=rests,
            verticals=[_stem_down(head_x=200, head_y=120), _stem_down(head_x=300, head_y=120)],
            beams=[_block(left=186, top=181, width=102, height=10)],
            ledgers=[],
            dots=[],
            curves=[],
            octave_strokes=[],
        )
    )

    assert [rest.staff for rest in links.rests] == [0, 1]


def test_a_dot_and_an_accidental_go_to_their_head() -> None:
    links: Links = _link(
        heads=[_head(x=200, y=150)],
        signs=[PlacedSign(layer=Layer.ACCIDENTAL, kind=Kind.SHARP, box=(160, 130, 175, 170))],
        dots=[_block(left=222, top=148, width=5, height=5)],
    )

    assert links.heads[0].accidental == Kind.SHARP
    assert len(links.heads[0].dots) == 1
