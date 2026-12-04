"""The notes and rests of a page's measures: how long each is written and which pitch it is."""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from omr.read.kinds import Kind
from omr.read.rules.attributes import Attributes, Clef
from omr.read.rules.links import Links
from omr.read.rules.measures import Measure
from omr.read.staves import Staff, spacing_of

STEPS: str = "CDEFGAB"
SEMITONES: dict[str, int] = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_ORDER: str = "FCGDAEB"
# the note a clef puts on its line, counted in steps from C0: G4, F3, C4
_CLEF_NOTES: dict[Kind, int] = {Kind.CLEF_G: 32, Kind.CLEF_F: 24, Kind.CLEF_C: 28}
_ALTERS: dict[Kind, int] = {
    Kind.DOUBLE_FLAT: -2,
    Kind.FLAT: -1,
    Kind.NATURAL: 0,
    Kind.SHARP: 1,
    Kind.NATURAL_SHARP: 1,
    Kind.DOUBLE_SHARP: 2,
}
# in quarter notes
_REST_VALUES: dict[Kind, Fraction] = {
    Kind.REST_WHOLE: Fraction(4),
    Kind.REST_HALF: Fraction(2),
    Kind.REST_QUARTER: Fraction(1),
    Kind.REST_8TH: Fraction(1, 2),
    Kind.REST_16TH: Fraction(1, 4),
    Kind.REST_32ND: Fraction(1, 8),
    Kind.REST_64TH: Fraction(1, 16),
}

# in staff spacings: dots this close in x are one column: a chord has one dot for each head, a
# double dot two columns
_DOT_COLUMN: float = 0.3


@dataclass(frozen=True, slots=True)
class Note:
    """One note of one stem: a head with two stems is two notes. ``value`` is the written length
    in quarter notes; notes with the same ``stem`` are a chord; ``staff`` 0 is the upper one and
    ``head`` the number of the head on the page. The pitch is the sounding one; ``shift`` is how
    many octaves an octave line moves it from where it is written."""

    head: int
    staff: int
    x: float
    y: float
    value: Fraction
    dots: int
    stem: int | None
    step: str
    alter: int
    octave: int
    shift: int = 0

    @property
    def midi(self) -> int:
        """The sounding pitch as a MIDI note number."""
        return 12 * (self.octave + 1) + SEMITONES[self.step] + self.alter


@dataclass(frozen=True, slots=True)
class Rest:
    """``height`` is how far above the middle line of its staff it stands, in staff spacings."""

    staff: int
    x: float
    y: float
    value: Fraction
    dots: int
    height: float = 0.0


@dataclass(frozen=True, slots=True)
class MeasureNotes:
    notes: tuple[Note, ...]
    rests: tuple[Rest, ...]


def _dotted(*, value: Fraction, dots: int) -> Fraction:
    return value * (2 - Fraction(1, 2 ** min(dots, 3)))


def _columns(*, xs: Sequence[float], spacing: float) -> int:
    ordered: list[float] = sorted(xs)
    return sum(
        1
        for index, x in enumerate(ordered)
        if index == 0 or x - ordered[index - 1] > _DOT_COLUMN * spacing
    )


def read_notes(
    *, links: Links, measures: Sequence[Measure], attributes: Sequence[Attributes]
) -> list[MeasureNotes]:
    """The notes and rests of each measure of one page, in the measures' order.

    ``measures`` are the page's and ``attributes`` those of the same measures.
    """
    if not measures:
        return []
    spacing: float = spacing_of(staves=links.staves)
    # the head a curve starts at, by the head it ends at
    from_of: dict[int, int] = {curve.second: curve.first for curve in links.curves}
    # the alteration each head was read with
    altered: dict[int, int] = {}
    result: list[MeasureNotes] = []
    for measure, given in zip(measures, attributes, strict=True):
        pair: tuple[Staff, Staff] = (measure.system.upper, measure.system.lower)
        own: tuple[int, int] = (links.staves.index(pair[0]), links.staves.index(pair[1]))
        notes: list[Note] = []
        # alterations written earlier in the measure, by staff and note
        written: dict[tuple[int, int], int] = {}
        for number_of_head, head in sorted(enumerate(links.heads), key=lambda item: item[1].x):
            if not (measure.left < head.x < measure.right and head.staff in own):
                continue
            staff: int = own.index(head.staff)
            clef: Clef = given.clefs[staff]
            for change in given.clef_changes:
                if change.staff == staff and change.x < head.x:
                    clef = change.clef
            # steps up from the bottom line of the staff
            position: int = round((pair[staff].lines[-1] - head.y) / (pair[staff].spacing / 2))
            number: int = _CLEF_NOTES[clef.kind] - 2 * (clef.line - 1) + position
            step: str = STEPS[number % 7]
            if head.accidental is not None:
                written[(staff, number)] = _ALTERS[head.accidental]
            in_key: int = 0
            if given.fifths > 0 and step in _SHARP_ORDER[: given.fifths]:
                in_key = 1
            elif given.fifths < 0 and step in _SHARP_ORDER[given.fifths :]:
                in_key = -1
            alter: int = written.get((staff, number), in_key)
            # a tied note keeps the alteration it is tied from, over a barline too
            start: int | None = from_of.get(number_of_head)
            if (
                head.accidental is None
                and start is not None
                and start in altered
                and abs(links.heads[start].y - head.y) < pair[staff].spacing / 4
            ):
                alter = altered[start]
            altered[number_of_head] = alter
            shift: int = next(
                (
                    line.octaves
                    for line in links.octaves
                    if line.staff == head.staff
                    and line.left - spacing <= head.x <= line.right + spacing / 2
                ),
                0,
            )

            longest: int = min((links.stems[stem].level for stem in head.stems), default=0)
            carried: Sequence[int | None] = head.stems or (None,)
            for own_stem in carried:
                level: int = links.stems[own_stem].level if own_stem is not None else 0
                dot_xs: list[float] = (
                    [x for member in links.stems[own_stem].heads for x in links.heads[member].dots]
                    if own_stem is not None
                    else list(head.dots)
                )
                # on a head of two stems the dot goes with the longer note
                dot_count: int = _columns(xs=dot_xs, spacing=spacing) if level == longest else 0
                base: Fraction = Fraction(1, 2**level)
                if head.kind is Kind.HEAD_WHOLE:
                    base = Fraction(4)
                elif head.kind is Kind.HEAD_HALF:
                    base = Fraction(2)
                notes.append(
                    Note(
                        head=number_of_head,
                        staff=staff,
                        x=head.x,
                        y=head.y,
                        value=_dotted(value=base, dots=dot_count),
                        dots=min(dot_count, 3),
                        stem=own_stem,
                        step=step,
                        alter=alter,
                        octave=number // 7 + shift,
                        shift=shift,
                    )
                )

        rests: list[Rest] = []
        for rest in links.rests:
            if not (measure.left < rest.x < measure.right and rest.staff in own):
                continue
            dot_count = _columns(xs=rest.dots, spacing=spacing)
            rests.append(
                Rest(
                    staff=own.index(rest.staff),
                    x=rest.x,
                    y=rest.y,
                    value=_dotted(value=_REST_VALUES[rest.kind], dots=dot_count),
                    dots=min(dot_count, 3),
                    height=(pair[own.index(rest.staff)].lines[2] - rest.y)
                    / pair[own.index(rest.staff)].spacing,
                )
            )
        result.append(MeasureNotes(notes=tuple(notes), rests=tuple(rests)))
    return result
