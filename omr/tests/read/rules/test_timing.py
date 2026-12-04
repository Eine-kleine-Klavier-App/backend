"""Starts of notes in hand-made measures of 4/4; staff lines are 10 pixels apart."""

from collections.abc import Sequence
from fractions import Fraction

from omr.read.kinds import Kind
from omr.read.rules.attributes import Attributes, Clef
from omr.read.rules.links import Beam, Links, Tuplet
from omr.read.rules.measures import Measure, System
from omr.read.rules.notes import MeasureNotes, Note, Rest
from omr.read.rules.timing import MeasureTimes, read_times
from omr.read.staves import Staff

_UPPER: Staff = Staff(lines=(100.0, 110.0, 120.0, 130.0, 140.0), left=0, right=600)
_LOWER: Staff = Staff(lines=(200.0, 210.0, 220.0, 230.0, 240.0), left=0, right=600)


def _note(
    *, head: int, x: float, value: str, staff: int = 0, y: float = 120, stem: int | None = None
) -> Note:
    return Note(
        head=head,
        staff=staff,
        x=x,
        y=y if staff == 0 else y + 100,
        value=Fraction(value),
        dots=0,
        stem=stem,
        step="C",
        alter=0,
        octave=4,
    )


def _rest(*, x: float, value: str, staff: int) -> Rest:
    return Rest(staff=staff, x=x, y=120 + 100 * staff, value=Fraction(value), dots=0)


def _read(
    *,
    notes: Sequence[Note],
    rests: Sequence[Rest] = (),
    beams: Sequence[Beam] = (),
    time: tuple[int, int] = (4, 4),
    tuplets: Sequence[Tuplet] = (),
) -> MeasureTimes:
    links: Links = Links(
        shape=(300, 600),
        staves=[_UPPER, _LOWER],
        heads=[],
        stems=[],
        rests=[],
        signs=[],
        lines=[],
        beams=beams,
        doubts=[],
        tuplets=list(tuplets),
    )
    return read_times(
        links=links,
        measures=[Measure(system=System(upper=_UPPER, lower=_LOWER), left=0, right=600)],
        attributes=[
            Attributes(
                clefs=(Clef(kind=Kind.CLEF_G, line=2), Clef(kind=Kind.CLEF_F, line=4)),
                clef_changes=(),
                fifths=0,
                time=time,
            )
        ],
        notes=[MeasureNotes(notes=tuple(notes), rests=tuple(rests))],
    )[0]


def test_the_next_column_starts_when_the_earliest_note_ends() -> None:
    times: MeasureTimes = _read(
        notes=[
            _note(head=0, x=70, value="1", stem=0),
            _note(head=1, x=160, value="1", stem=1),
            _note(head=2, x=250, value="2", stem=2),
            _note(head=3, x=70, value="4", staff=1),
        ]
    )

    assert times.notes == (Fraction(0), Fraction(1), Fraction(2), Fraction(0))
    assert times.doubts == ()


def test_a_rest_that_opens_its_staff_a_little_apart_starts_with_the_measure() -> None:
    times: MeasureTimes = _read(
        notes=[
            _note(head=0, x=70, value="1", staff=1, stem=0),
            _note(head=1, x=160, value="3", staff=1, stem=1),
        ],
        # set 12 pixels right of the first note, with lines 10 apart
        rests=[_rest(x=82, value="2", staff=0)],
    )

    assert (times.notes, times.rests) == ((Fraction(0), Fraction(1)), (Fraction(0),))


def test_heads_touching_sideways_start_together() -> None:
    times: MeasureTimes = _read(
        notes=[
            _note(head=0, x=70, value="4", y=125),
            _note(head=1, x=82, value="4", y=120),
            _note(head=2, x=70, value="4", staff=1),
        ]
    )

    assert times.notes == (Fraction(0), Fraction(0), Fraction(0))


def test_a_chord_of_one_stem_starts_as_one() -> None:
    times: MeasureTimes = _read(
        notes=[
            _note(head=0, x=70, value="4", stem=0, y=130),
            _note(head=1, x=100, value="4", stem=0, y=105),
            _note(head=2, x=70, value="4", staff=1),
        ]
    )

    assert times.notes == (Fraction(0), Fraction(0), Fraction(0))


def test_a_lone_whole_rest_takes_no_column() -> None:
    times: MeasureTimes = _read(
        notes=[
            _note(head=0, x=100, value="2", stem=0),
            _note(head=1, x=350, value="4", stem=1),
        ],
        rests=[_rest(x=300, value="4", staff=1)],
        time=(6, 4),
    )

    assert times.notes == (Fraction(0), Fraction(2))
    assert times.rests == (Fraction(0),)
    assert times.doubts == ()


def _number(*, x: float, number: int = 3) -> Tuplet:
    """A tuplet number over the upper staff, by no beam."""
    return Tuplet(number=number, x=x, y=81, staff=0, stems=())


def test_a_number_shortens_the_notes_around_it_that_are_as_long_as_it_says() -> None:
    # a quarter and an eighth under a "3", then three plain quarters
    times: MeasureTimes = _read(
        notes=[
            _note(head=0, x=60, value="1", stem=0),
            _note(head=1, x=140, value="1/2", stem=1),
            _note(head=2, x=200, value="1", stem=2),
            _note(head=3, x=300, value="1", stem=3),
            _note(head=4, x=400, value="1", stem=4),
            _note(head=5, x=60, value="4", staff=1),
        ],
        tuplets=[_number(x=100)],
    )

    assert times.tuplets == {0: (3, 2), 1: (3, 2)}
    assert times.notes[:5] == (
        Fraction(0),
        Fraction(2, 3),
        Fraction(1),
        Fraction(2),
        Fraction(3),
    )
    assert times.doubts == ()


def test_five_sixteenths_under_a_five_take_the_time_of_four() -> None:
    times: MeasureTimes = _read(
        notes=[
            *(_note(head=n, x=60 + 20 * n, value="1/4", stem=n) for n in range(5)),
            *(_note(head=5 + n, x=200 + 100 * n, value="1", stem=5 + n) for n in range(3)),
            _note(head=8, x=60, value="4", staff=1),
        ],
        tuplets=[_number(x=100, number=5)],
    )

    assert times.tuplets == dict.fromkeys(range(5), (5, 4))
    assert times.notes[5:8] == (Fraction(1), Fraction(2), Fraction(3))


def test_a_number_that_fits_no_notes_is_doubted() -> None:
    # five quarters: too long for the bar, and no three notes that a "3" could count
    times: MeasureTimes = _read(
        notes=[
            *(_note(head=n, x=60 + 40 * n, value="1", stem=n) for n in range(2)),
            _note(head=2, x=200, value="3", stem=2),
        ],
        tuplets=[_number(x=300)],
    )

    assert times.tuplets == {}
    assert "a tuplet number counts no notes that fit it" in times.doubts


def test_three_equal_notes_under_a_beam_are_a_triplet_when_the_measure_runs_over() -> None:
    times: MeasureTimes = _read(
        notes=[
            *(_note(head=n, x=60 + 40 * n, value="1/2", stem=n) for n in range(3)),
            _note(head=3, x=200, value="1", stem=3),
            _note(head=4, x=260, value="2", stem=4),
            _note(head=5, x=60, value="4", staff=1),
        ],
        beams=[Beam(stems=(0, 1, 2))],
    )

    assert times.tuplets == {0: (3, 2), 1: (3, 2), 2: (3, 2)}
    assert times.notes[:5] == (
        Fraction(0),
        Fraction(1, 3),
        Fraction(2, 3),
        Fraction(1),
        Fraction(2),
    )
    assert times.doubts == ("triplets were assumed from the length of the measure",)


def test_a_lost_beam_leaves_the_measure_too_long() -> None:
    times: MeasureTimes = _read(
        notes=[
            *(_note(head=n, x=60 + 60 * n, value="1", stem=n) for n in range(5)),
            _note(head=5, x=60, value="4", staff=1),
        ]
    )

    assert "the notes do not add up to the time signature" in times.doubts
    assert [times.notes[n] for n in range(5)] == [0, 1, 2, 3, 4]


def test_a_note_that_ends_past_the_barline_is_marked() -> None:
    times: MeasureTimes = _read(
        notes=[
            *(_note(head=n, x=60 + 60 * n, value="1", stem=n) for n in range(5)),
            _note(head=5, x=60, value="4", staff=1),
        ]
    )

    assert times.past == frozenset({4})
    assert times.rests_past == frozenset()


def test_a_staff_left_empty_is_doubted() -> None:
    times: MeasureTimes = _read(notes=[_note(head=0, x=70, value="4")])

    assert times.doubts == ("a staff is not filled to the end of the measure",)
