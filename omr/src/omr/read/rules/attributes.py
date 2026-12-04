"""The clefs, key signature and time signature of every measure of a piece, from the signs of its
pages: a sign holds from where it stands until the next one of its sort."""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product
from math import prod

import numpy as np

from omr.read.kinds import DIGITS, Kind
from omr.read.layers import Layer
from omr.read.rules.links import LinkedSign, Links
from omr.read.rules.measures import Measure, System
from omr.read.staves import Staff
from omr.read.symbols import TAKEN_FROM, PlacedSign

# in staff spacings: the digits of a time signature lie between the staff's outer lines
_TIME_MARGIN: float = 0.5
# the lines these clefs stand on, from the bottom one; another clef says it by where it is drawn
_CLEF_LINES: dict[Kind, int] = {Kind.CLEF_G: 2, Kind.CLEF_F: 4}
_COMMON_TIMES: dict[Kind, tuple[int, int]] = {Kind.TIME_COMMON: (4, 4), Kind.TIME_CUT: (2, 2)}
# the note values a beat may be
BEAT_TYPES: tuple[int, ...] = (1, 2, 4, 8, 16, 32)


@dataclass(frozen=True, slots=True)
class PageMeasures:
    """A page's measures and what stands on it, linked."""

    measures: Sequence[Measure]
    links: Links


@dataclass(frozen=True, slots=True)
class Clef:
    kind: Kind
    # the staff line it stands on, 1 the bottom one
    line: int


@dataclass(frozen=True, slots=True)
class ClefChange:
    """A new clef inside a measure: staff 0 is the upper one, ``x`` where it stands."""

    staff: int
    x: float
    clef: Clef


@dataclass(frozen=True, slots=True)
class Attributes:
    """What a measure is read with: the clefs it starts with, upper staff first, the changes
    inside it, the key as sharps (negative for flats) and the time as (beats, beat type), None
    while no time signature was seen. ``reread`` says that the time signature standing here was
    read by other than the likeliest names of its digits."""

    clefs: tuple[Clef, Clef]
    clef_changes: tuple[ClefChange, ...]
    fifths: int
    time: tuple[int, int] | None
    reread: bool = False


def _likeliest_time(
    *, digits: Sequence[tuple[int, PlacedSign]]
) -> tuple[tuple[int, int] | None, bool]:
    """The time the digits give, each as (row, sign), the upper row first, and whether other than
    their likeliest names give it. When the likeliest names give no time there can be, the
    likeliest other reading among the names offered that does is taken."""
    offered: list[list[tuple[Kind, float]]] = [
        [
            (sign.kind, sign.chance_of(sign.kind)),
            *(
                (kind, chance)
                for kind, chance in sign.names
                if kind in DIGITS and kind is not sign.kind and chance >= TAKEN_FROM
            ),
        ]
        for _, sign in digits
    ]
    best: tuple[float, tuple[int, int], bool] | None = None
    # the first combination is the likeliest names
    for number, names in enumerate(product(*offered)):
        rows: list[str] = ["", ""]
        for (row, _), (kind, _chance) in zip(digits, names, strict=True):
            rows[row] += str(DIGITS.index(kind))
        if not (rows[0] and rows[1] and int(rows[0]) and int(rows[1]) in BEAT_TYPES):
            continue
        if number == 0:
            return (int(rows[0]), int(rows[1])), False
        chance: float = prod(chance for _, chance in names)
        if best is None or chance > best[0]:
            best = (chance, (int(rows[0]), int(rows[1])), True)
    if best is not None:
        return best[1], best[2]
    # no reading is a time there can be: the likeliest one is handed on as it stands
    rows = ["", ""]
    for row, sign in digits:
        rows[row] += str(DIGITS.index(sign.kind))
    return ((int(rows[0]), int(rows[1])) if rows[0] and rows[1] and int(rows[1]) else None), False


def read_attributes(*, pages: Sequence[PageMeasures]) -> list[Attributes]:
    """One entry per measure of the pages, in their order and the measures' order."""
    # every measure with its place in reading order: (page, system on the page, right edge)
    places: list[tuple[int, int, float]] = []
    measures: list[Measure] = []
    # the signs of each measure with the system they stand in, as (page, system on the page)
    held: dict[int, list[tuple[tuple[int, int], LinkedSign]]] = {}
    # the systems of each page from the top one
    systems_of: list[list[System]] = [
        list(dict.fromkeys(measure.system for measure in page.measures)) for page in pages
    ]
    for number, page in enumerate(pages):
        for measure in page.measures:
            places.append((number, systems_of[number].index(measure.system), measure.right))
            measures.append(measure)

    for number, page in enumerate(pages):
        for linked in page.links.signs:
            staff_drawn: Staff = page.links.staves[linked.staff]
            system: int | None = next(
                (
                    index
                    for index, item in enumerate(systems_of[number])
                    if staff_drawn in (item.upper, item.lower)
                ),
                None,
            )
            # a staff that is in no system holds no measure either
            if system is None:
                continue
            x: float = (linked.sign.box[0] + linked.sign.box[2]) / 2
            # the first measure that ends to the right of the sign, in reading order: a courtesy
            # sign after the last barline and a clef before a repeat sign fall where they hold
            for index, place in enumerate(places):
                if place > (number, system, x):
                    held.setdefault(index, []).append(((number, system), linked))
                    break

    clefs: list[Clef] = [Clef(kind=Kind.CLEF_G, line=2), Clef(kind=Kind.CLEF_F, line=4)]
    fifths: int = 0
    time: tuple[int, int] | None = None
    # clefs drawn after the last note of their measure, waiting for the next one
    waiting: dict[int, list[tuple[tuple[int, int], LinkedSign]]] = {}
    result: list[Attributes] = []
    for index, measure in enumerate(measures):
        number, system, _ = places[index]
        links: Links = pages[number].links
        # the x of the notes and rests of this measure, on each of its two staves
        placed: list[tuple[float, int]] = [(head.x, head.staff) for head in links.heads] + [
            (rest.x, rest.staff) for rest in links.rests
        ]
        own_of: list[list[float]] = [
            [
                x
                for x, drawn in placed
                if measure.left < x < measure.right and links.staves[drawn] == staff
            ]
            for staff in (measure.system.upper, measure.system.lower)
        ]
        signs: list[tuple[tuple[int, int], LinkedSign]] = sorted(
            held.get(index, []) + waiting.pop(index, []),
            key=lambda item: (item[0], item[1].sign.box[0]),
        )

        start: list[Clef] = list(clefs)
        changes: list[ClefChange] = []
        for where, linked in signs:
            sign: PlacedSign = linked.sign
            if sign.layer is not Layer.CLEF:
                continue
            x = (sign.box[0] + sign.box[2]) / 2
            y: float = (sign.box[1] + sign.box[3]) / 2
            staff: Staff = pages[where[0]].links.staves[linked.staff]
            number_of_staff: int = int(staff == systems_of[where[0]][where[1]].lower)
            line: int = _CLEF_LINES.get(
                sign.kind, 5 - int(np.argmin([abs(y - value) for value in staff.lines]))
            )
            clef: Clef = Clef(kind=sign.kind, line=line)

            own: list[float] = own_of[number_of_staff]
            here: bool = where == (number, system)
            before: bool = here and any(other < x for other in own)
            after: bool = not here or any(other > x for other in own) or not own
            if before and not after:
                waiting.setdefault(index + 1, []).append((where, linked))
                continue
            clefs[number_of_staff] = clef
            if before:
                changes.append(ClefChange(staff=number_of_staff, x=x, clef=clef))
            else:
                start[number_of_staff] = clef

        # a key or time signature of the upper staff speaks for both, and stands before every note
        # and rest of its measure; of two printings (a courtesy one and the repeated one) the
        # later system's counts
        first_x: float = min((other for own in own_of for other in own), default=measure.right)
        upper: dict[Layer, dict[tuple[int, int], list[PlacedSign]]] = {
            Layer.KEY_SIGNATURE: {},
            Layer.TIME_SIGNATURE: {},
        }
        for where, linked in signs:
            sign = linked.sign
            if sign.layer not in upper:
                continue
            x = (sign.box[0] + sign.box[2]) / 2
            y = (sign.box[1] + sign.box[3]) / 2
            top: Staff = systems_of[where[0]][where[1]].upper
            if pages[where[0]].links.staves[linked.staff] != top:
                continue
            if where == (number, system) and x > first_x:
                continue
            outside: float = max(top.lines[0] - y, y - top.lines[-1])
            if sign.layer is Layer.TIME_SIGNATURE and outside > _TIME_MARGIN * top.spacing:
                continue
            upper[sign.layer].setdefault(where, []).append(sign)

        if upper[Layer.KEY_SIGNATURE]:
            kinds: list[Kind] = [
                sign.kind for sign in upper[Layer.KEY_SIGNATURE][max(upper[Layer.KEY_SIGNATURE])]
            ]
            fifths = kinds.count(Kind.SHARP) - kinds.count(Kind.FLAT)

        reread: bool = False
        if upper[Layer.TIME_SIGNATURE]:
            where = max(upper[Layer.TIME_SIGNATURE])
            middle: float = systems_of[where[0]][where[1]].upper.lines[2]
            # the upper row of digits is the number of beats, the lower one the beat type
            digits: list[tuple[int, PlacedSign]] = []
            for sign in sorted(upper[Layer.TIME_SIGNATURE][where], key=lambda item: item.box[0]):
                if sign.kind in _COMMON_TIMES:
                    time = _COMMON_TIMES[sign.kind]
                elif sign.kind in DIGITS:
                    digits.append((int((sign.box[1] + sign.box[3]) / 2 > middle), sign))
            read: tuple[int, int] | None
            read, reread = _likeliest_time(digits=digits)
            time = read or time

        result.append(
            Attributes(
                clefs=(start[0], start[1]),
                clef_changes=tuple(changes),
                fifths=fifths,
                time=time,
                reread=reread,
            )
        )
    return result
