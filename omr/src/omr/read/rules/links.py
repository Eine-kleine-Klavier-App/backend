"""Whose each sign of a page is: the one place where heads get their staff, stems, dots and
accidentals, stems their beams or flag, and rests and clefs their staff. Geometry only: nothing
here knows a clef or a key."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import combinations

import numpy as np
from numpy.typing import NDArray

from omr.read.kinds import DIGITS, Kind
from omr.read.layers import Layer
from omr.read.staves import Staff, spacing_of
from omr.read.symbols import TAKEN_FROM, Blob, PageSymbols, PlacedSign, paint_of

_FLAG_LEVELS: dict[Kind, int] = {
    Kind.FLAG_8TH: 1,
    Kind.FLAG_16TH: 2,
    Kind.FLAG_32ND: 3,
    Kind.FLAG_64TH: 4,
}
_ACCIDENTALS: tuple[Kind, ...] = (
    Kind.DOUBLE_FLAT,
    Kind.FLAT,
    Kind.NATURAL,
    Kind.SHARP,
    Kind.NATURAL_SHARP,
    Kind.DOUBLE_SHARP,
)
_OF_STAVES: tuple[Layer, ...] = (Layer.CLEF, Layer.KEY_SIGNATURE, Layer.TIME_SIGNATURE)

# All distances below are in staff spacings.
# a stem is a thin vertical blob at least this tall
_STEM_HEIGHT: float = 1.2
_STEM_WIDTH: float = 0.8
# a head's stem passes this far to the side of its centre, and reaches this far past it
_STEM_NEAR: float = 0.2
_STEM_FAR: float = 0.85
_STEM_OVERHANG: float = 0.35
# a dot stands to the right of its head or rest, at about its height
_DOT_FROM: float = 0.7
_DOT_TO: float = 2.4
_DOT_RISE: float = 0.7
# beams are looked for this far from the tip towards the heads, just beside the stem
_BEAMS_REACH: float = 4.0
_BESIDE_STEM: float = 0.4
# an accidental stands at most this far left of its head, and this near its height; a flat says
# its line with its lower half, which ends this far above the bottom of its box
_ACCIDENTAL_REACH: float = 4.0
_ACCIDENTAL_LEVEL: float = 0.35
_FLAT_BELOW_LINE: float = 0.5
# the ledger lines of a head off the staves are looked for this far to either side of its centre
_LEDGER_ASIDE: float = 0.3
# a stem usually stands this far to the side of its head's centre: the nearest to it is taken
_STEM_USUAL: float = 0.6
# a flag starts this near the stem's x and the stem's tip
_FLAG_ASIDE: float = 0.35
_FLAG_FROM_TIP: float = 0.8
# beams are looked for no nearer the heads than this; a run of paint beside the stem is a beam
# when at least this thick, and a run as thick as two beams with their gap is two that touch
_BEAMS_CLEAR: float = 0.6
_BEAM_THINNEST: float = 0.2
_BEAM_STEP: float = 0.6
# the second dot of a double dot stands this far right of the first at most, at its height
_NEXT_DOT: float = 0.9
_DOTS_LEVEL: float = 0.25
# a speck shorter than this is no dash of an octave line
_SHORTEST_DASH: float = 0.25
# an end of a tie or slur lies this far from its head: past it towards the other end, short of
# it, and above or below
_CURVE_PAST: float = 2.0
_CURVE_SHORT: float = 0.8
_CURVE_ASIDE: float = 1.8
# the dashes of an octave line follow one another at about the height of its figure
_DASH_GAP: float = 3.0
_DASH_ASIDE: float = 1.5
_OCTAVES: dict[Kind, int] = {Kind.OCTAVE_8: 1, Kind.OCTAVE_15: 2}
# the digits of one tuplet number stand this close, at one height, and the number of a beam this
# near the tips of its stems, beyond them, at the middle of the stems it counts. A fingering, which
# hangs on its heads, seldom stands so
_DIGITS_APART: float = 1.2
_DIGITS_LEVEL: float = 0.5
_NUMBER_BY_BEAM: float = 3.0
_NUMBER_OFF_MIDDLE: float = 0.5
# a rest off the staves is a beam's when it stands no farther than this past its stems to either
# side, and this near the beam itself
_REST_ASIDE: float = 0.5
_REST_BY_BEAM: float = 3.0


@dataclass(frozen=True, slots=True)
class Stem:
    """A vertical line that holds heads; ``level`` is how many beams or which flag it carries
    (0 none, 1 an eighth's, 2 a sixteenth's) and ``heads`` the numbers of its heads."""

    x: float
    top: int
    bottom: int
    up: bool
    level: int
    heads: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class LinkedHead:
    """A notehead with what is its own: the staff by its number on the page, the numbers of its
    stems (a head may have two), the x of its dots and its accidental."""

    kind: Kind
    x: float
    y: float
    staff: int
    stems: tuple[int, ...]
    dots: tuple[float, ...]
    accidental: Kind | None


@dataclass(frozen=True, slots=True)
class LinkedRest:
    kind: Kind
    x: float
    y: float
    staff: int
    dots: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class LinkedSign:
    """A clef or a sign of a key or time signature, with its staff."""

    sign: PlacedSign
    staff: int


@dataclass(frozen=True, slots=True)
class Beam:
    """The stems joined by beams, by their numbers: strokes that share a stem count as one. A stem
    under a stroke that passes no other is in no group, though its ``level`` counts the stroke."""

    stems: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Doubt:
    """A link that may be wrong. It stays as made and is only reported."""

    reason: str
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class Curve:
    """A tie or a slur, by the numbers of the heads at its two ends."""

    first: int
    second: int


@dataclass(frozen=True, slots=True)
class OctaveLine:
    """The heads of ``staff`` from ``left`` to ``right`` sound ``octaves`` higher than written
    (lower when negative)."""

    staff: int
    left: float
    right: float
    octaves: int


@dataclass(frozen=True, slots=True)
class Tuplet:
    """A tuplet number and what it counts: the stems of the beam it stands by, or, when it is
    by none, what stands on ``staff`` around it."""

    number: int
    x: float
    y: float
    staff: int
    stems: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Links:
    """``lines`` are the vertical lines no head holds: barlines are among them."""

    shape: tuple[int, int]
    staves: Sequence[Staff]
    heads: Sequence[LinkedHead]
    stems: Sequence[Stem]
    rests: Sequence[LinkedRest]
    signs: Sequence[LinkedSign]
    lines: Sequence[Blob]
    beams: Sequence[Beam]
    doubts: Sequence[Doubt]
    curves: Sequence[Curve] = ()
    octaves: Sequence[OctaveLine] = ()
    tuplets: Sequence[Tuplet] = ()


@dataclass(frozen=True, slots=True)
class _Head:
    """A head before it is linked: its kind, centre and staff."""

    kind: Kind
    x: float
    y: float
    staff: int


# a thin vertical blob that may be a stem: its number, x, top and bottom
type _Candidate = tuple[int, float, int, int]


def _centre(*, sign: PlacedSign) -> tuple[float, float]:
    return (sign.box[0] + sign.box[2]) / 2, (sign.box[1] + sign.box[3]) / 2


def _place_heads(*, symbols: PageSymbols, spacing: float) -> list[tuple[_Head, PlacedSign]]:
    """Each head with its staff: the one it lies on, or the one its ledger lines lead to; a head
    off the staves with no ledger lines is not a note. With each head goes the sign it is."""
    staves: Sequence[Staff] = symbols.staves
    ledgers: NDArray[np.bool_] = paint_of(blobs=symbols.ledgers, shape=symbols.shape)
    heads: list[tuple[_Head, PlacedSign]] = []
    for sign in symbols.heads:
        x, y = _centre(sign=sign)
        nearest: int = min(range(len(staves)), key=lambda number: abs(y - staves[number].lines[2]))
        if staves[nearest].lines[0] <= y <= staves[nearest].lines[-1]:
            heads.append((_Head(kind=sign.kind, x=x, y=y, staff=nearest), sign))
            continue
        columns: slice = slice(
            max(0, round(x - _LEDGER_ASIDE * spacing)), round(x + _LEDGER_ASIDE * spacing)
        )
        above: list[int] = [n for n, staff in enumerate(staves) if staff.lines[-1] < y][-1:]
        below: list[int] = [n for n, staff in enumerate(staves) if staff.lines[0] > y][:1]
        # the staves all of the head's ledger lines lead to, and those some of them do: paint
        # may miss a line, a mark that is no note has none
        whole: list[int] = []
        some: list[int] = []
        for number, edge, away in (
            *((n, staves[n].lines[-1], 1) for n in above),
            *((n, staves[n].lines[0], -1) for n in below),
        ):
            # the ledger lines the head needs to belong to this staff
            needed: int = int(abs(y - edge) / spacing + 0.25)
            painted: list[bool] = [
                bool(ledgers[row - 2 : row + 3, columns].any())
                for row in (round(edge + away * line * spacing) for line in range(1, needed + 1))
            ]
            if all(painted):
                whole.append(number)
            elif any(painted):
                some.append(number)
        reached: list[int] = whole or some
        if not reached:
            continue
        staff: int = reached[0] if len(reached) == 1 else nearest
        heads.append((_Head(kind=sign.kind, x=x, y=y, staff=staff), sign))
    return heads


def _stems_of_heads(
    *,
    heads: Sequence[_Head],
    signs: Sequence[PlacedSign],
    candidates: Sequence[_Candidate],
    spacing: float,
) -> list[list[int]]:
    """The stems each head stands beside, as numbers of candidates: at most one to each side.
    A head named whole is looked at too when a name with a stem is likely enough."""
    stems_of: list[list[int]] = []
    for head, sign in zip(heads, signs, strict=True):
        kind: Kind = head.kind
        x: float = head.x
        y: float = head.y
        near: list[tuple[float, bool, bool, int]] = []
        whole: bool = kind is Kind.HEAD_WHOLE
        if (
            not whole
            or max(sign.chance_of(Kind.HEAD_HALF), sign.chance_of(Kind.HEAD_BLACK)) >= TAKEN_FROM
        ):
            for index, (_, at, top, bottom) in enumerate(candidates):
                aside: float = at - x
                if (
                    _STEM_NEAR * spacing <= abs(aside) <= _STEM_FAR * spacing
                    and top - _STEM_OVERHANG * spacing <= y <= bottom + _STEM_OVERHANG * spacing
                ):
                    # the usual side: up from the right of the head, down from its left
                    usual: bool = (aside > 0 and top < y - spacing) or (
                        aside < 0 and bottom > y + spacing
                    )
                    near.append((abs(abs(aside) - _STEM_USUAL * spacing), aside > 0, usual, index))
        chosen: dict[bool, int] = {}
        for _, right_side, usual, index in sorted(near):
            if usual and right_side not in chosen:
                chosen[right_side] = index
        # a stem on the unusual side is no reason to doubt that a head is whole
        stems_of.append(
            list(chosen.values()) or ([] if whole else [item[3] for item in sorted(near)[:1]])
        )
    return stems_of


def _choose_heads(
    *,
    heads: Sequence[_Head],
    signs: Sequence[PlacedSign],
    levels: Sequence[Sequence[int]],
    doubts: list[Doubt],
) -> list[_Head]:
    """The heads with what each is taken to be. The likeliest name stands unless what the head
    carries contradicts it and another name offered is likely enough: a half or black head
    without a stem may be whole, a whole head with a stem is not, and a half head under a beam
    or with a flag may be black. ``levels`` holds the level of each stem of each head."""
    chosen: list[_Head] = []
    for head, sign, carried in zip(heads, signs, levels, strict=True):
        kind: Kind = head.kind
        taken: Kind = kind
        if not carried:
            if kind is not Kind.HEAD_WHOLE:
                if sign.chance_of(Kind.HEAD_WHOLE) >= TAKEN_FROM:
                    taken = Kind.HEAD_WHOLE
                else:
                    doubts.append(
                        Doubt(reason="a head that needs a stem has none", x=head.x, y=head.y)
                    )
        elif kind is Kind.HEAD_WHOLE:
            # its stem was looked for only because one of these is likely enough
            taken = max((Kind.HEAD_HALF, Kind.HEAD_BLACK), key=sign.chance_of)
        elif (
            kind is Kind.HEAD_HALF
            and any(carried)
            and sign.chance_of(Kind.HEAD_BLACK) >= TAKEN_FROM
        ):
            taken = Kind.HEAD_BLACK
        if taken is not kind:
            doubts.append(
                Doubt(reason="a head was read as its second likely name", x=head.x, y=head.y)
            )
        chosen.append(replace(head, kind=taken))
    return chosen


def _build_stems(
    *,
    symbols: PageSymbols,
    heads: Sequence[_Head],
    candidates: Sequence[_Candidate],
    members_of: Mapping[int, Sequence[int]],
    spacing: float,
    doubts: list[Doubt],
) -> tuple[list[Stem], list[Beam]]:
    """The stems, in the order of ``members_of``, each with how many beams or what flag it
    carries, and the groups of stems that beams join."""
    # each stroke of beam paint under its own number
    strokes: NDArray[np.int32] = np.zeros(symbols.shape, dtype=np.int32)
    for stroke, blob in enumerate(symbols.beams, start=1):
        window: NDArray[np.int32] = strokes[
            blob.top : blob.top + blob.mask.shape[0], blob.left : blob.left + blob.mask.shape[1]
        ]
        window[blob.mask] = stroke
    # the stems each stroke passes
    passed: dict[int, set[int]] = {}
    flags: list[PlacedSign] = [sign for sign in symbols.signs if sign.layer is Layer.FLAG]
    stems: list[Stem] = []
    for index, members in members_of.items():
        _, at, top, bottom = candidates[index]
        ys: list[float] = [heads[member].y for member in members]
        up: bool = sum(ys) / len(ys) > (top + bottom) / 2
        tip: int = top if up else bottom
        flag: list[int] = [
            _FLAG_LEVELS[sign.kind]
            for sign in flags
            if abs(sign.box[0] - at) <= _FLAG_ASIDE * spacing
            and abs((sign.box[1] if up else sign.box[3]) - tip) <= _FLAG_FROM_TIP * spacing
        ]
        if up:
            first: int = max(0, int(tip - _BESIDE_STEM * spacing))
            last: int = max(
                0, int(min(tip + _BEAMS_REACH * spacing, min(ys) - _BEAMS_CLEAR * spacing))
            )
        else:
            first = max(0, int(max(tip - _BEAMS_REACH * spacing, max(ys) + _BEAMS_CLEAR * spacing)))
            last = int(tip + _BESIDE_STEM * spacing) + 1
        crossed: list[int] = [0]
        for column in (round(at - _BESIDE_STEM * spacing), round(at + _BESIDE_STEM * spacing)):
            if not 0 <= column < strokes.shape[1]:
                continue
            beside: NDArray[np.int32] = strokes[first:last, column]
            edges: NDArray[np.int_] = np.flatnonzero(
                np.diff((beside > 0).astype(np.int8), prepend=0, append=0)
            )
            total: int = 0
            for start, end in zip(edges[::2], edges[1::2], strict=True):
                if end - start > _BEAM_THINNEST * spacing:
                    # a run as thick as two beams is two that touch
                    total += max(1, round((end - start) / (_BEAM_STEP * spacing)))
                    # a flagged stem is under no beam, whatever passes beside it
                    for stroke in [] if flag else np.unique(beside[start:end]).tolist():
                        passed.setdefault(stroke, set()).add(len(stems))
            crossed.append(total)
        if flag and max(crossed) > 0:
            doubts.append(Doubt(reason="a stem with both a flag and a beam", x=at, y=tip))
        level: int = max(flag) if flag else max(crossed)
        stems.append(Stem(x=at, top=top, bottom=bottom, up=up, level=level, heads=tuple(members)))

    joined: list[set[int]] = []
    for group in passed.values():
        merged: set[int] = set(group)
        for other in [other for other in joined if other & merged]:
            merged |= other
            joined.remove(other)
        joined.append(merged)
    groups: list[Beam] = [Beam(stems=tuple(sorted(group))) for group in joined if len(group) > 1]
    return stems, sorted(groups, key=lambda beam: beam.stems)


def _link_dots(
    *,
    symbols: PageSymbols,
    anchors: Sequence[tuple[float, float]],
    spacing: float,
) -> dict[int, list[float]]:
    """The x of the dots of each anchor, a head or a rest: a dot belongs to the nearest one on its
    left, and a second dot follows the first."""
    spots: list[tuple[float, float]] = []
    for blob in symbols.dots:
        rows_of_dot, columns_of_dot = np.nonzero(blob.mask)
        spots.append(
            (blob.left + float(columns_of_dot.mean()), blob.top + float(rows_of_dot.mean()))
        )
    dots_of: dict[int, list[float]] = {}
    placed: list[tuple[float, float, int]] = []
    for x, y in sorted(spots):
        after: list[tuple[float, int]] = [
            (x - px, owner)
            for px, py, owner in placed
            if 0 < x - px <= _NEXT_DOT * spacing and abs(y - py) <= _DOTS_LEVEL * spacing
        ]
        beside: list[tuple[float, float, int]] = [
            (x - ax, abs(y - ay), owner)
            for owner, (ax, ay) in enumerate(anchors)
            if _DOT_FROM * spacing <= x - ax <= _DOT_TO * spacing
            and abs(y - ay) <= _DOT_RISE * spacing
        ]
        if not after and not beside:
            continue
        owner = min(after)[1] if after else min(beside)[2]
        dots_of.setdefault(owner, []).append(x)
        placed.append((x, y, owner))
    return dots_of


def _link_accidentals(
    *, symbols: PageSymbols, heads: Sequence[_Head], spacing: float
) -> dict[int, Kind]:
    """The accidental of each head that has one: the nearest head to the right of the sign, on its
    line or space, takes it."""
    accidentals: dict[int, Kind] = {}
    for sign in symbols.signs:
        if sign.layer is not Layer.ACCIDENTAL or sign.kind not in _ACCIDENTALS:
            continue
        # a flat says its line with its lower half, the others with their middle
        height_of: float = (
            sign.box[3] - _FLAT_BELOW_LINE * spacing
            if sign.kind in (Kind.FLAT, Kind.DOUBLE_FLAT)
            else (sign.box[1] + sign.box[3]) / 2
        )
        targets: list[tuple[float, int]] = [
            (head.x - sign.box[2], index)
            for index, head in enumerate(heads)
            if 0 < head.x - sign.box[2] <= _ACCIDENTAL_REACH * spacing
            and abs(head.y - height_of) <= _ACCIDENTAL_LEVEL * spacing
        ]
        if targets:
            accidentals[min(targets)[1]] = sign.kind
    return accidentals


def _link_curves(*, symbols: PageSymbols, heads: Sequence[_Head], spacing: float) -> list[Curve]:
    """The curves with a head at each end, on one staff; one that runs off the system has none.
    A head takes one curve from each side, the nearest ends first, so that the curves of a chord
    do not all go to one of its heads."""
    # (distance, curve, side, head): side 0 is the left end of the curve, 1 its right end
    reaches: list[tuple[float, int, int, int]] = []
    for number, blob in enumerate(symbols.curves):
        width: int = blob.mask.shape[1]
        if width < spacing:
            continue
        # the side of the curve, where it is and which way its head lies
        for side, columns, x, towards in (
            (0, blob.mask[:, :3], float(blob.left), 1),
            (1, blob.mask[:, -3:], float(blob.left + width), -1),
        ):
            y: float = blob.top + float(np.nonzero(columns)[0].mean())
            reaches.extend(
                (abs(x - head.x) + abs(y - head.y), number, side, index)
                for index, head in enumerate(heads)
                if -_CURVE_SHORT * spacing <= (x - head.x) * towards <= _CURVE_PAST * spacing
                and abs(y - head.y) <= _CURVE_ASIDE * spacing
            )

    ends: dict[tuple[int, int], int] = {}
    taken: set[tuple[int, int]] = set()
    for _, number, side, head in sorted(reaches):
        if (number, side) not in ends and (head, side) not in taken:
            ends[(number, side)] = head
            taken.add((head, side))
    curves: list[Curve] = []
    for number in range(len(symbols.curves)):
        first: int | None = ends.get((number, 0))
        second: int | None = ends.get((number, 1))
        if (
            first is not None
            and second is not None
            and heads[first].x < heads[second].x
            and heads[first].staff == heads[second].staff
        ):
            curves.append(Curve(first=first, second=second))
    return curves


def _link_octaves(*, symbols: PageSymbols, spacing: float) -> list[OctaveLine]:
    """The octave lines: a figure "8" or "15" with dashes after it. The line says which staff it
    is for: dashes along the top of the figure, with a hook down, stand over their staff; dashes
    along its foot, with a hook up, stand under it. A figure with no line, such as a page number,
    is none."""
    staves: Sequence[Staff] = symbols.staves
    lines: list[OctaveLine] = []
    strokes: list[Blob] = sorted(symbols.octave_strokes, key=lambda blob: blob.left)
    for sign in symbols.signs:
        if sign.kind not in _OCTAVES:
            continue
        x, y = _centre(sign=sign)
        right: float = sign.box[2]
        # the row each dash or hook runs along: its fullest one
        rows: list[int] = []
        for blob in strokes:
            middle: float = blob.top + blob.mask.shape[0] / 2
            # a speck of paint is no dash
            if (
                blob.mask.shape[1] >= _SHORTEST_DASH * spacing
                and x <= blob.left <= right + _DASH_GAP * spacing
                and abs(middle - y) <= _DASH_ASIDE * spacing
            ):
                right = max(right, blob.left + blob.mask.shape[1])
                rows.append(blob.top + int(blob.mask.sum(axis=1).argmax()))
        if right <= sign.box[2] + spacing:
            continue
        over: bool = float(np.median(rows)) < y
        number: int = min(
            range(len(staves)),
            key=lambda item: (
                # a staff on the side the line is for comes before any on the other
                (staves[item].lines[2] > y) != over,
                abs(staves[item].lines[2] - y),
            ),
        )
        lines.append(
            OctaveLine(
                staff=number,
                left=sign.box[0],
                right=right,
                octaves=_OCTAVES[sign.kind] * (1 if over else -1),
            )
        )
    return lines


def _link_tuplets(
    *, symbols: PageSymbols, stems: Sequence[Stem], beams: Sequence[Beam], spacing: float
) -> list[Tuplet]:
    """The tuplet numbers the digits make, each with the beam it stands by."""
    placed: list[tuple[float, float, str]] = sorted(
        (*_centre(sign=sign), str(DIGITS.index(sign.kind)))
        for sign in symbols.signs
        if sign.layer is Layer.TUPLET and sign.kind in DIGITS
    )
    joined: list[list[tuple[float, float, str]]] = []
    for digit in placed:
        for group in joined:
            if (
                0 < digit[0] - group[-1][0] <= _DIGITS_APART * spacing
                and abs(digit[1] - group[-1][1]) <= _DIGITS_LEVEL * spacing
            ):
                group.append(digit)
                break
        else:
            joined.append([digit])
    tuplets: list[Tuplet] = []
    for group in joined:
        x: float = sum(x for x, _, _ in group) / len(group)
        y: float = group[0][1]
        # (distance to the nearest tip, the beam)
        beside: list[tuple[float, Beam]] = []
        for beam in beams:
            under: list[Stem] = [stems[stem] for stem in beam.stems]
            across: list[float] = sorted(stem.x for stem in under)
            if not any(
                abs((first + last) / 2 - x) <= _NUMBER_OFF_MIDDLE * spacing
                for first, last in combinations(across, 2)
            ):
                continue
            # how far the number is past the tips: above an upward stem, below a downward one
            beyond: list[float] = []
            for stem in under:
                tip: int = stem.top if stem.up else stem.bottom
                if (y < tip) == stem.up:
                    beyond.append(abs(tip - y))
            if beyond and min(beyond) <= _NUMBER_BY_BEAM * spacing:
                beside.append((min(beyond), beam))
        tuplets.append(
            Tuplet(
                number=int("".join(text for _, _, text in group)),
                x=x,
                y=y,
                staff=min(
                    range(len(symbols.staves)),
                    key=lambda number: abs(y - symbols.staves[number].lines[2]),
                ),
                stems=min(beside, key=lambda item: item[0])[1].stems if beside else (),
            )
        )
    return tuplets


def link_page(*, symbols: PageSymbols) -> Links:
    staves: Sequence[Staff] = symbols.staves
    if not staves:
        return Links(
            shape=symbols.shape,
            staves=staves,
            heads=[],
            stems=[],
            rests=[],
            signs=[],
            lines=list(symbols.verticals),
            beams=[],
            doubts=[],
        )
    spacing: float = spacing_of(staves=staves)
    doubts: list[Doubt] = []
    placed: list[tuple[_Head, PlacedSign]] = _place_heads(symbols=symbols, spacing=spacing)
    heads: list[_Head] = [head for head, _ in placed]
    sign_of: list[PlacedSign] = [sign for _, sign in placed]

    # stems: the thin vertical blobs a head stands beside; the rest are lines
    candidates: list[_Candidate] = [
        (number, blob.left + blob.mask.shape[1] / 2, blob.top, blob.top + blob.mask.shape[0])
        for number, blob in enumerate(symbols.verticals)
        if blob.mask.shape[0] >= _STEM_HEIGHT * spacing
        and blob.mask.shape[1] <= _STEM_WIDTH * spacing
    ]
    stems_of: list[list[int]] = _stems_of_heads(
        heads=heads, signs=sign_of, candidates=candidates, spacing=spacing
    )
    members_of: dict[int, list[int]] = {}
    for head, held in enumerate(stems_of):
        for index in held:
            members_of.setdefault(index, []).append(head)
    number_of: dict[int, int] = {index: number for number, index in enumerate(members_of)}
    taken: set[int] = {candidates[index][0] for index in members_of}
    lines: list[Blob] = [
        blob for number, blob in enumerate(symbols.verticals) if number not in taken
    ]
    stems: list[Stem]
    beams: list[Beam]
    stems, beams = _build_stems(
        symbols=symbols,
        heads=heads,
        candidates=candidates,
        members_of=members_of,
        spacing=spacing,
        doubts=doubts,
    )
    heads = _choose_heads(
        heads=heads,
        signs=sign_of,
        levels=[[stems[number_of[index]].level for index in held] for held in stems_of],
        doubts=doubts,
    )

    rest_signs: list[PlacedSign] = [sign for sign in symbols.signs if sign.layer is Layer.REST]
    dots_of: dict[int, list[float]] = _link_dots(
        symbols=symbols,
        anchors=[(head.x, head.y) for head in heads] + [_centre(sign=sign) for sign in rest_signs],
        spacing=spacing,
    )
    accidentals: dict[int, Kind] = _link_accidentals(symbols=symbols, heads=heads, spacing=spacing)

    rests: list[LinkedRest] = []
    for offset, sign in enumerate(rest_signs):
        x, y = _centre(sign=sign)
        staff: int = min(range(len(staves)), key=lambda number: abs(y - staves[number].lines[2]))
        # a rest off the staves that hangs by a beam is of the voice the beam is of, though
        # another staff may be nearer: the next system's, under a beam below the lower staff
        if not any(held.lines[0] <= y <= held.lines[-1] for held in staves):
            # (distance to the beam, the staff of its heads)
            by_beam: list[tuple[float, int]] = []
            for beam in beams:
                under: list[Stem] = sorted(
                    (stems[number] for number in beam.stems), key=lambda stem: stem.x
                )
                if not (
                    under[0].x - _REST_ASIDE * spacing <= x <= under[-1].x + _REST_ASIDE * spacing
                ):
                    continue
                of_beam: set[int] = {heads[head].staff for stem in under for head in stem.heads}
                line: float = float(
                    np.interp(
                        x,
                        [stem.x for stem in under],
                        [stem.top if stem.up else stem.bottom for stem in under],
                    )
                )
                # a beam across two staves tells nothing
                if len(of_beam) == 1 and abs(y - line) <= _REST_BY_BEAM * spacing:
                    by_beam.append((abs(y - line), of_beam.pop()))
            if by_beam:
                staff = min(by_beam)[1]
        rests.append(
            LinkedRest(
                kind=sign.kind,
                x=x,
                y=y,
                staff=staff,
                dots=tuple(dots_of.get(len(heads) + offset, [])),
            )
        )
    signs: list[LinkedSign] = [
        LinkedSign(
            sign=sign,
            staff=min(
                range(len(staves)),
                key=lambda number: abs(_centre(sign=sign)[1] - staves[number].lines[2]),
            ),
        )
        for sign in symbols.signs
        if sign.layer in _OF_STAVES
    ]
    return Links(
        shape=symbols.shape,
        staves=staves,
        heads=[
            LinkedHead(
                kind=head.kind,
                x=head.x,
                y=head.y,
                staff=head.staff,
                stems=tuple(number_of[index] for index in stems_of[number]),
                dots=tuple(dots_of.get(number, [])),
                accidental=accidentals.get(number),
            )
            for number, head in enumerate(heads)
        ],
        stems=stems,
        rests=rests,
        signs=signs,
        lines=lines,
        beams=beams,
        doubts=doubts,
        curves=_link_curves(symbols=symbols, heads=heads, spacing=spacing),
        octaves=_link_octaves(symbols=symbols, spacing=spacing),
        tuplets=_link_tuplets(symbols=symbols, stems=stems, beams=beams, spacing=spacing),
    )
