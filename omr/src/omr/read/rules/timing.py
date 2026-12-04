"""When each note and rest of a measure starts, from what stands together on the page, and what
makes the reading of a measure doubtful. Lengths are taken as read and never changed."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import combinations, pairwise

from omr.read.rules.attributes import Attributes
from omr.read.rules.links import Links, Tuplet
from omr.read.rules.measures import Measure
from omr.read.rules.notes import MeasureNotes
from omr.read.staves import Staff, spacing_of

# the time of a piece that shows no time signature
DEFAULT_TIME: tuple[int, int] = (4, 4)
# how long a note of a triplet sounds, of its written length
TRIPLET: Fraction = Fraction(2, 3)
# triplets are not tried beyond this many candidate groups in a measure
_MOST_GROUPS: int = 8
# the notes in whose time a tuplet of the printed number is played
_NORMAL: dict[int, int] = {2: 3, 3: 2, 4: 3, 5: 4, 6: 4, 7: 4, 8: 6, 9: 8}

# All distances are in staff spacings, between centres. Heads stand one above another, or touch
# sideways as the two heads of a second do.
_STACKED: float = 0.9
# a whole head is wider, and the notes of a fast run stand some 1.5 apart
_TOUCHING_ACROSS: float = 1.45
_TOUCHING_ACROSS_WHOLE: float = 1.7
_TOUCHING_UP: float = 0.6
# a rest that opens its staff may be set this far right of what the measure begins with
_OPENING_REST: float = 1.5
# how far above and below a system a doubt of the links still belongs to it
_SYSTEM_MARGIN: float = 4.0
_WHOLE_REST: Fraction = Fraction(4)


# (actual, normal): three in the time of two is (3, 2)
type Ratio = tuple[int, int]


@dataclass(frozen=True, slots=True)
class MeasureTimes:
    """Starts in quarter notes from the barline, in the order of the measure's notes and rests.
    ``filling`` are the numbers of the rests that stand for the whole measure; ``tuplets`` and
    ``rest_tuplets`` hold the ratio of the notes and rests that stand in a tuplet; ``past`` and
    ``rests_past`` the numbers of the notes and rests that end after the measure's length, which
    the score leaves out."""

    notes: tuple[Fraction, ...]
    rests: tuple[Fraction, ...]
    filling: frozenset[int]
    doubts: tuple[str, ...]
    tuplets: Mapping[int, Ratio] = field(default_factory=dict)
    rest_tuplets: Mapping[int, Ratio] = field(default_factory=dict)
    past: frozenset[int] = frozenset()
    rests_past: frozenset[int] = frozenset()


def sounding(*, value: Fraction, ratio: Ratio | None) -> Fraction:
    """How long a note or rest written as ``value`` sounds."""
    return value if ratio is None else value * ratio[1] / ratio[0]


@dataclass(frozen=True, slots=True)
class _Unit:
    """What starts and ends as one: the notes of a stem, a note without a stem, or a rest."""

    value: Fraction
    staves: frozenset[int]
    # the (x, y) of its heads, or of the rest
    places: tuple[tuple[float, float], ...]
    notes: tuple[int, ...]
    heads: frozenset[int]
    stem: int | None
    rest: int | None
    # a rest of the whole measure stands in the middle of it and takes no column
    fills: bool


def bar_length(*, time: tuple[int, int] | None) -> Fraction:
    """The length of a measure in quarter notes."""
    beats, beat_type = time or DEFAULT_TIME
    return Fraction(4 * beats, beat_type)


def _units_of(*, read: MeasureNotes, length: Fraction) -> list[_Unit]:
    chords: dict[tuple[str, int], list[int]] = {}
    for number, note in enumerate(read.notes):
        key: tuple[str, int] = ("note", number) if note.stem is None else ("stem", note.stem)
        chords.setdefault(key, []).append(number)

    units: list[_Unit] = [
        _Unit(
            value=read.notes[members[0]].value,
            staves=frozenset(read.notes[member].staff for member in members),
            places=tuple((read.notes[member].x, read.notes[member].y) for member in members),
            notes=tuple(members),
            heads=frozenset(read.notes[member].head for member in members),
            stem=read.notes[members[0]].stem,
            rest=None,
            fills=False,
        )
        for members in chords.values()
    ]
    # how much stands on each staff
    held: Counter[int] = Counter(
        [note.staff for note in read.notes] + [rest.staff for rest in read.rests]
    )
    for number, rest in enumerate(read.rests):
        # a whole rest that is alone on its staff stands for the measure, however long it is
        fills: bool = rest.value == _WHOLE_REST and (held[rest.staff] == 1 or length <= _WHOLE_REST)
        units.append(
            _Unit(
                value=length if fills else rest.value,
                staves=frozenset((rest.staff,)),
                places=((rest.x, rest.y),),
                notes=(),
                heads=frozenset(),
                stem=None,
                rest=number,
                fills=fills,
            )
        )
    return units


def _stand_together(*, first: _Unit, second: _Unit, spacing: float) -> bool:
    if first.heads & second.heads:
        return True
    reach: float = (
        _TOUCHING_ACROSS_WHOLE
        if max(first.value, second.value) >= _WHOLE_REST
        else _TOUCHING_ACROSS
    )
    for x, y in first.places:
        for other_x, other_y in second.places:
            across: float = abs(x - other_x)
            if across <= _STACKED * spacing:
                return True
            # only heads touch: a rest is told by its column alone
            if (
                first.rest is None
                and second.rest is None
                and across <= reach * spacing
                and abs(y - other_y) <= _TOUCHING_UP * spacing
            ):
                return True
    return False


def _columns_of(*, units: Sequence[_Unit], spacing: float) -> list[list[int]]:
    """The units that start together, as chains of what stands together, from left to right."""
    chain_of: list[int] = list(range(len(units)))
    for first, second in combinations(range(len(units)), 2):
        if units[first].fills or units[second].fills or chain_of[first] == chain_of[second]:
            continue
        if _stand_together(first=units[first], second=units[second], spacing=spacing):
            old: int = chain_of[second]
            chain_of = [chain_of[first] if chain == old else chain for chain in chain_of]
    columns: dict[int, list[int]] = {}
    for number, unit in enumerate(units):
        if not unit.fills:
            columns.setdefault(chain_of[number], []).append(number)
    ordered: list[list[int]] = sorted(
        columns.values(),
        key=lambda column: min(x for number in column for x, _ in units[number].places),
    )
    # a rest that opens its staff starts with the measure, though it is set a little apart
    place: int = 1
    while place < len(ordered):
        column: list[int] = ordered[place]
        before: set[int] = {
            staff for held in ordered[:place] for number in held for staff in units[number].staves
        }
        if all(
            units[number].rest is not None
            and not units[number].staves & before
            and units[number].places[0][0] - units[ordered[0][0]].places[0][0]
            <= _OPENING_REST * spacing
            for number in column
        ):
            ordered[0] = ordered[0] + ordered.pop(place)
        else:
            place += 1
    return ordered


def _starts_of(*, units: Sequence[_Unit], columns: Sequence[Sequence[int]]) -> list[Fraction]:
    """The start of each unit: a column begins when the earliest note still sounding ends."""
    starts: list[Fraction] = [Fraction(0)] * len(units)
    now: Fraction = Fraction(0)
    ends: list[Fraction] = []
    for column in columns:
        now = min((end for end in ends if end > now), default=now)
        for number in column:
            starts[number] = now
            ends.append(now + units[number].value)
    return starts


def _with_triplets(
    *,
    units: Sequence[_Unit],
    length: Fraction,
    links: Links,
    spacing: float,
    counted: frozenset[int] = frozenset(),
) -> tuple[list[_Unit], set[int]]:
    """The units with some of them shortened to triplets, and the numbers of those: tried only
    when the measure runs over its length, and kept only when it then ends exactly there with
    every note ending where another starts. Three equal notes under one beam may be a triplet;
    ``counted`` are the units a printed number already shortened."""
    candidates: list[list[int]] = []
    for beam in links.beams:
        under: list[int] = sorted(
            (number for number, unit in enumerate(units) if unit.stem in beam.stems),
            key=lambda number: units[number].places[0][0],
        )
        if (
            len(under) % 3 == 0
            and len({units[number].value for number in under}) == 1
            and not counted.intersection(under)
        ):
            candidates.extend(under[first : first + 3] for first in range(0, len(under), 3))
    if not candidates or len(candidates) > _MOST_GROUPS:
        return list(units), set()
    starts: list[Fraction] = _starts_of(
        units=units, columns=_columns_of(units=units, spacing=spacing)
    )
    if max(start + unit.value for start, unit in zip(starts, units, strict=True)) <= length:
        return list(units), set()

    # the most groups first: a passage in triplets is in triplets throughout
    for size in range(len(candidates), 0, -1):
        for chosen in combinations(candidates, size):
            shortened: set[int] = {number for group in chosen for number in group}
            tried: list[_Unit] = [
                replace(unit, value=unit.value * TRIPLET) if number in shortened else unit
                for number, unit in enumerate(units)
            ]
            starts = _starts_of(units=tried, columns=_columns_of(units=tried, spacing=spacing))
            ends: list[Fraction] = [
                start + unit.value for start, unit in zip(starts, tried, strict=True)
            ]
            if max(ends) == length and {*ends} <= {*starts, length}:
                return tried, shortened
    return list(units), set()


def _with_numbers(
    *,
    units: Sequence[_Unit],
    tuplets: Sequence[Tuplet],
    spacing: float,
) -> tuple[list[_Unit], dict[int, Ratio], int]:
    """The units with those each printed number counts shortened, the ratio of each of them, and
    how many numbers windows none. A number counts units that follow one another around it, among
    the chords of its beam or what stands on its staff, and are together as long as the number
    of its shortest."""
    ratios: dict[int, Ratio] = {}
    unread: int = 0
    for tuplet in tuplets:
        x: float = tuplet.x
        number: int = tuplet.number
        normal: int | None = _NORMAL.get(number)
        if normal is None:
            unread += 1
            continue
        among: list[int] = [
            index
            for index, unit in enumerate(units)
            if (
                unit.stem in tuplet.stems
                if tuplet.stems
                else tuplet.staff in unit.staves and not unit.fills
            )
        ]
        among.sort(key=lambda index: units[index].places[0][0])
        # (distance of the middle from the number, difference of the count, the units)
        windows: list[tuple[float, int, list[int]]] = []
        for first in range(len(among)):
            for last in range(first + 1, len(among)):
                window: list[int] = among[first : last + 1]
                left: float = units[window[0]].places[0][0]
                right: float = units[window[-1]].places[0][0]
                total: Fraction = sum((units[i].value for i in window), start=Fraction(0))
                if (
                    left - spacing <= x <= right + spacing
                    and total == number * min(units[i].value for i in window)
                    and not any(i in ratios for i in window)
                ):
                    windows.append((abs((left + right) / 2 - x), abs(len(window) - number), window))
        if not windows:
            unread += 1
            continue
        for index in min(windows)[2]:
            ratios[index] = (number, normal)
    shortened: list[_Unit] = [
        replace(unit, value=sounding(value=unit.value, ratio=ratios[index]))
        if index in ratios
        else unit
        for index, unit in enumerate(units)
    ]
    return shortened, ratios, unread


def _doubts_of(
    *,
    units: Sequence[_Unit],
    starts: Sequence[Fraction],
    length: Fraction,
    links: Links,
) -> list[str]:
    """The checks of a measure. A measure that does not add up also fails the check of the ends;
    the others are independent."""
    if not units:
        return []
    doubts: list[str] = []
    ends: list[Fraction] = [start + unit.value for start, unit in zip(starts, units, strict=True)]
    if max(ends) != length:
        doubts.append("the notes do not add up to the time signature")
    points: set[Fraction] = {*starts, length}
    if any(end not in points for end in ends):
        doubts.append("a note ends where nothing else starts")

    for staff in (0, 1):
        covered: Fraction = Fraction(0)
        for start, end in sorted(
            (starts[number], ends[number])
            for number, unit in enumerate(units)
            if staff in unit.staves
        ):
            if start > covered:
                break
            covered = max(covered, end)
        if covered < length:
            doubts.append("a staff is not filled to the end of the measure")
            break

    # the (start, staff) of every rest
    rest_starts: set[tuple[Fraction, int]] = {
        (starts[number], staff)
        for number, unit in enumerate(units)
        if unit.rest is not None
        for staff in unit.staves
    }
    for beam in links.beams:
        under: list[int] = sorted(
            (number for number, unit in enumerate(units) if unit.stem in beam.stems),
            key=lambda number: starts[number],
        )
        if any(
            starts[later] != ends[earlier]
            and not (
                starts[later] > ends[earlier]
                and any(
                    (ends[earlier], staff) in rest_starts
                    for staff in units[earlier].staves | units[later].staves
                )
            )
            for earlier, later in pairwise(under)
        ):
            doubts.append("notes under one beam do not follow one another")
            break
    return doubts


def read_times(
    *,
    links: Links,
    measures: Sequence[Measure],
    attributes: Sequence[Attributes],
    notes: Sequence[MeasureNotes],
) -> list[MeasureTimes]:
    """The starts of each measure of one page, in the measures' order.

    ``measures`` are the page's, ``attributes`` and ``notes`` those of the same measures.
    """
    if not measures:
        return []
    spacing: float = spacing_of(staves=links.staves)
    result: list[MeasureTimes] = []
    for measure, given, read in zip(measures, attributes, notes, strict=True):
        length: Fraction = bar_length(time=given.time)
        # the staves of the measure's system, the upper one first
        upper_lower: tuple[Staff, Staff] = (measure.system.upper, measure.system.lower)
        numbers: list[Tuplet] = [
            tuplet
            for tuplet in links.tuplets
            if measure.left < tuplet.x < measure.right and links.staves[tuplet.staff] in upper_lower
        ]
        units: list[_Unit] = _units_of(read=read, length=length)
        ratios: dict[int, Ratio] = {}
        unread: int = 0
        guessed: set[int] = set()
        # a tuplet only shortens: where the bar does not run over without it, what looks like a
        # tuplet number is a fingering or text
        if numbers and any(
            start + unit.value > length
            for start, unit in zip(
                _starts_of(units=units, columns=_columns_of(units=units, spacing=spacing)),
                units,
                strict=True,
            )
        ):
            units, ratios, unread = _with_numbers(
                units=units,
                tuplets=[
                    replace(tuplet, staff=upper_lower.index(links.staves[tuplet.staff]))
                    for tuplet in numbers
                ],
                spacing=spacing,
            )
        # a group with no printed number, often the one after a numbered group: the length of
        # the measure alone can tell
        units, guessed = _with_triplets(
            units=units, length=length, links=links, spacing=spacing, counted=frozenset(ratios)
        )
        ratios.update(dict.fromkeys(guessed, (3, 2)))
        starts: list[Fraction] = _starts_of(
            units=units, columns=_columns_of(units=units, spacing=spacing)
        )
        doubts: list[str] = _doubts_of(units=units, starts=starts, length=length, links=links)
        if guessed:
            doubts.append("triplets were assumed from the length of the measure")
        if unread:
            doubts.append("a tuplet number counts no notes that fit it")
        # a chord is read as long as its first note
        if any(len({read.notes[note].value for note in unit.notes}) > 1 for unit in units):
            doubts.append("the notes of a chord differ in length")
        top: float = measure.system.upper.lines[0] - _SYSTEM_MARGIN * spacing
        bottom: float = measure.system.lower.lines[-1] + _SYSTEM_MARGIN * spacing
        doubts.extend(
            doubt.reason
            for doubt in links.doubts
            if measure.left < doubt.x < measure.right and top <= doubt.y <= bottom
        )

        note_starts: list[Fraction] = [Fraction(0)] * len(read.notes)
        rest_starts: list[Fraction] = [Fraction(0)] * len(read.rests)
        for unit, start in zip(units, starts, strict=True):
            if unit.rest is not None:
                rest_starts[unit.rest] = start
            for number in unit.notes:
                note_starts[number] = start
        filling: frozenset[int] = frozenset(
            unit.rest for unit in units if unit.fills and unit.rest is not None
        )
        tuplets: dict[int, Ratio] = {
            note: ratio for i, ratio in ratios.items() for note in units[i].notes
        }
        rest_tuplets: dict[int, Ratio] = {
            rest: ratio for i, ratio in ratios.items() if (rest := units[i].rest) is not None
        }
        result.append(
            MeasureTimes(
                notes=tuple(note_starts),
                rests=tuple(rest_starts),
                filling=filling,
                doubts=tuple(dict.fromkeys(doubts)),
                tuplets=tuplets,
                rest_tuplets=rest_tuplets,
                # what does not fit in the measure is decided once, here: the voices and the score
                # both leave it out
                past=frozenset(
                    number
                    for number, note in enumerate(read.notes)
                    if note_starts[number] + sounding(value=note.value, ratio=tuplets.get(number))
                    > length
                ),
                rests_past=frozenset(
                    number
                    for number, rest in enumerate(read.rests)
                    if rest_starts[number]
                    + (
                        length
                        if number in filling
                        else sounding(value=rest.value, ratio=rest_tuplets.get(number))
                    )
                    > length
                ),
            )
        )
    return result
