"""The strands of a measure: what goes into one voice as a whole (a chord, or the chords of a beam
with the rests between them), with the measure's rests, ties and phrasing slurs. It is what every
way of finding the voices takes."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction

from omr.read.rules.links import Links
from omr.read.rules.notes import MeasureNotes
from omr.read.rules.timing import MeasureTimes, sounding


@dataclass(frozen=True, slots=True)
class Chord:
    """The notes of one stem, or notes without a stem that start together and are as long; ``low``
    and ``high`` its lowest and highest note."""

    start: Fraction
    end: Fraction
    pitch: float
    size: int
    low: float
    high: float


@dataclass(slots=True)
class Strand:
    """What goes into one voice as a whole: a chord, or the chords of a beam with the rests between
    them. ``staff`` is the one most of its notes stand on."""

    staff: int
    up: bool | None
    chords: list[Chord] = field(default_factory=list)
    notes: list[int] = field(default_factory=list)
    # the rests between its chords, by their number in the measure, and when they sound
    rests: list[int] = field(default_factory=list)
    rest_spans: list[tuple[Fraction, Fraction]] = field(default_factory=list)
    # nothing else of the staff sounds while it does
    alone: bool = False

    @property
    def start(self) -> Fraction:
        return self.chords[0].start

    @property
    def end(self) -> Fraction:
        return max(chord.end for chord in self.chords)

    @property
    def pitch(self) -> float:
        return sum(chord.pitch for chord in self.chords) / len(self.chords)


@dataclass(frozen=True, slots=True)
class MeasureInput:
    """What a measure holds, both staves, as the seating needs it. ``strands`` in the order they
    start; ``rests`` those not between the chords of a strand, as (number, staff, start, end,
    height); ``ties`` the strands joined by a tie in the measure, the earlier first; ``ties_out``
    of each strand, the notes of the next measure its last chord is tied to."""

    strands: list[Strand]
    rests: list[tuple[int, int, Fraction, Fraction, float]]
    ties: list[tuple[int, int]]
    ties_out: list[frozenset[int]]
    length: Fraction
    # the strands a phrasing slur joins in the measure, the earlier first, and of each strand the
    # notes of the next measure a phrasing slur from it reaches
    slurs: list[tuple[int, int]]
    slurs_out: list[frozenset[int]]
    # of each strand, the notes of the next measure its beam or tuplet goes on to
    bound_out: list[frozenset[int]]


@dataclass(frozen=True, slots=True)
class PlacedChord:
    """A chord of a measure as the strands are gathered from it: the numbers of its notes in the
    measure, the staff of each, its stem, and the beam and the tuplet it stands in (None for
    none)."""

    chord: Chord
    notes: tuple[int, ...]
    staves: tuple[int, ...]
    up: bool | None
    beam: int | None
    tuplet: int | None = None


def gather_strands(
    *,
    chords: Sequence[PlacedChord],
    rests: Sequence[tuple[int, int, Fraction, Fraction]],
    rest_tuplets: Mapping[int, int | None] | None = None,
) -> list[Strand]:
    """The strands of a measure, of both staves: ``chords`` in the order they start, ``rests`` as
    (number, staff, start, end). What stands under one beam or in one tuplet is one strand, however
    its times were read: a beam and a tuplet that share a chord make one strand of both. A rest
    between the chords of a strand of its staff goes into it, and so does a rest of a tuplet
    (``rest_tuplets``: the tuplet of a rest, None where it is not known which) that touches the
    tuplet's strand."""
    # the strand of each beam and of each tuplet
    of_beam: dict[int, Strand] = {}
    of_tuplet: dict[int, Strand] = {}
    strands: list[Strand] = []
    for placed in chords:
        joined: list[Strand] = [
            strand
            for strand in (
                of_beam.get(placed.beam) if placed.beam is not None else None,
                of_tuplet.get(placed.tuplet) if placed.tuplet is not None else None,
            )
            if strand is not None
        ]
        grouped: Strand
        if not joined:
            grouped = Strand(staff=placed.staves[0], up=placed.up)
            strands.append(grouped)
        else:
            grouped = joined[0]
            # a beam and a tuplet begun apart meet in this chord: one strand of both
            for other in joined[1:]:
                if other is not grouped:
                    grouped.chords.extend(other.chords)
                    grouped.notes.extend(other.notes)
                    strands.remove(other)
                    for groups in (of_beam, of_tuplet):
                        for key, strand in groups.items():
                            if strand is other:
                                groups[key] = grouped
        if placed.beam is not None:
            of_beam.setdefault(placed.beam, grouped)
        if placed.tuplet is not None:
            of_tuplet.setdefault(placed.tuplet, grouped)
        grouped.chords.append(placed.chord)
        grouped.notes.extend(placed.notes)
    staff_of: dict[int, int] = {
        number: staff
        for placed in chords
        for number, staff in zip(placed.notes, placed.staves, strict=True)
    }
    for strand in strands:
        strand.chords.sort(key=lambda chord: chord.start)
        staves: list[int] = [staff_of[number] for number in strand.notes]
        strand.staff = max((0, 1), key=staves.count)
    tupleted: list[Strand] = list({id(strand): strand for strand in of_tuplet.values()}.values())

    for number, staff, rest_start, rest_end in rests:
        host: Strand | None = next(
            (
                strand
                for strand in strands
                if strand.staff == staff
                and strand.start < rest_start
                and rest_end < strand.end
                and all(
                    rest_end <= chord.start or rest_start >= chord.end for chord in strand.chords
                )
            ),
            None,
        )
        if host is None and rest_tuplets is not None and number in rest_tuplets:
            tuplet: int | None = rest_tuplets[number]
            host = (
                of_tuplet.get(tuplet)
                if tuplet is not None
                else next(
                    (
                        strand
                        for strand in tupleted
                        if strand.staff == staff
                        and (rest_end == strand.start or rest_start == strand.end)
                    ),
                    None,
                )
            )
        if host is not None:
            host.rests.append(number)
            host.rest_spans.append((rest_start, rest_end))
    return strands


def strands_of(
    *, links: Links, read: MeasureNotes, times: MeasureTimes, length: Fraction
) -> list[Strand]:
    """The strands of a measure, of both staves, in the order they start."""
    # the notes of each stem; a note without a stem is a chord of its own, which the seating may
    # join to another that starts with it and is as long
    chords: dict[tuple[int | None, int, Fraction, Fraction], list[int]] = {}
    for number, note in enumerate(read.notes):
        key: tuple[int | None, int, Fraction, Fraction] = (
            (note.stem, 0, Fraction(0), Fraction(0))
            if note.stem is not None
            else (None, number, times.notes[number], note.value)
        )
        chords.setdefault(key, []).append(number)

    placed: list[PlacedChord] = []
    for (stem, *_), members in sorted(chords.items(), key=lambda item: times.notes[item[1][0]]):
        start: Fraction = times.notes[members[0]]
        if members[0] in times.past:
            continue
        end: Fraction = start + sounding(
            value=read.notes[members[0]].value, ratio=times.tuplets.get(members[0])
        )
        placed.append(
            PlacedChord(
                chord=Chord(
                    start=start,
                    end=end,
                    pitch=sum(read.notes[member].midi for member in members) / len(members),
                    size=len(members),
                    low=min(read.notes[member].midi for member in members),
                    high=max(read.notes[member].midi for member in members),
                ),
                notes=tuple(members),
                staves=tuple(read.notes[member].staff for member in members),
                up=None if stem is None else links.stems[stem].up,
                beam=None
                if stem is None
                else next(
                    (number for number, beam in enumerate(links.beams) if stem in beam.stems),
                    None,
                ),
                tuplet=None
                if stem is None
                else next(
                    (number for number, tuplet in enumerate(links.tuplets) if stem in tuplet.stems),
                    None,
                ),
            )
        )
    rests: list[tuple[int, int, Fraction, Fraction]] = []
    for number, rest in enumerate(read.rests):
        rest_start: Fraction = times.rests[number]
        if number in times.rests_past:
            continue
        rests.append(
            (
                number,
                rest.staff,
                rest_start,
                rest_start
                + (
                    length
                    if number in times.filling
                    else sounding(value=rest.value, ratio=times.rest_tuplets.get(number))
                ),
            )
        )
    return gather_strands(
        chords=placed,
        rests=rests,
        rest_tuplets=dict.fromkeys(times.rest_tuplets),
    )


def _ties_of(
    *,
    links: Links,
    notes: Sequence[MeasureNotes],
    times: Sequence[MeasureTimes],
    lengths: Sequence[Fraction],
) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """The notes of a page a curve joins as a tie, as (measure, number in it): one pitch, the
    second starting as the first ends, in its measure or at the start of the next."""
    # the notes of each head, by the page's numbering of heads
    of_head: dict[int, list[tuple[int, int]]] = {}
    for measure, read in enumerate(notes):
        for number, note in enumerate(read.notes):
            of_head.setdefault(note.head, []).append((measure, number))
    ties: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for curve in links.curves:
        for first in of_head.get(curve.first, []):
            held = notes[first[0]].notes[first[1]]
            end: Fraction = times[first[0]].notes[first[1]] + sounding(
                value=held.value, ratio=times[first[0]].tuplets.get(first[1])
            )
            follows: list[tuple[int, int]] = [
                second
                for second in of_head.get(curve.second, [])
                if notes[second[0]].notes[second[1]].midi == held.midi
                and (
                    (second[0] == first[0] and times[second[0]].notes[second[1]] == end)
                    or (
                        second[0] == first[0] + 1
                        and times[second[0]].notes[second[1]] == 0
                        and end == lengths[first[0]]
                    )
                )
            ]
            if follows:
                ties.append((first, follows[0]))
                break
    return ties


def measure_inputs_of(
    *,
    links: Links,
    notes: Sequence[MeasureNotes],
    times: Sequence[MeasureTimes],
    lengths: Sequence[Fraction],
) -> list[MeasureInput]:
    """Each measure of a page as the seating needs it."""
    ties: list[tuple[tuple[int, int], tuple[int, int]]] = _ties_of(
        links=links, notes=notes, times=times, lengths=lengths
    )
    # a curve that is no tie is a phrasing slur, from the first note of its first head to the
    # first of its second, in the measure or into the next one
    first_note_of_head: dict[int, tuple[int, int]] = {}
    for measure, read in enumerate(notes):
        for number, note in enumerate(read.notes):
            first_note_of_head.setdefault(note.head, (measure, number))
    tied: set[tuple[tuple[int, int], tuple[int, int]]] = set(ties)
    slurs: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for curve in links.curves:
        if curve.first in first_note_of_head and curve.second in first_note_of_head:
            pair: tuple[tuple[int, int], tuple[int, int]] = (
                first_note_of_head[curve.first],
                first_note_of_head[curve.second],
            )
            if pair not in tied and 0 <= pair[1][0] - pair[0][0] <= 1:
                slurs.append(pair)
    # the beam and the tuplet of each note, by their numbers on the page: what stands under one in
    # two measures goes on over the barline
    groups_of: list[list[set[tuple[str, int]]]] = [
        [
            set()
            if note.stem is None
            else {
                ("beam", number)
                for number, beam in enumerate(links.beams)
                if note.stem in beam.stems
            }
            | {
                ("tuplet", number)
                for number, tuplet in enumerate(links.tuplets)
                if note.stem in tuplet.stems
            }
            for note in read.notes
        ]
        for read in notes
    ]
    result: list[MeasureInput] = []
    for measure, (read, timed, length) in enumerate(zip(notes, times, lengths, strict=True)):
        result.append(
            input_of_measure(
                strands=strands_of(links=links, read=read, times=timed, length=length),
                starts=timed.notes,
                rests=[
                    (
                        number,
                        rest.staff,
                        timed.rests[number],
                        timed.rests[number]
                        + (
                            length
                            if number in timed.filling
                            else sounding(value=rest.value, ratio=timed.rest_tuplets.get(number))
                        ),
                        rest.height,
                    )
                    for number, rest in enumerate(read.rests)
                    if number not in timed.rests_past
                ],
                ties=[
                    (first[1], second[1])
                    for first, second in ties
                    if first[0] == second[0] == measure
                ],
                ties_out=[
                    (first[1], second[1])
                    for first, second in ties
                    if first[0] == measure and second[0] == measure + 1
                ],
                length=length,
                slurs=[
                    (first[1], second[1])
                    for first, second in slurs
                    if first[0] == second[0] == measure
                ],
                slurs_out=[
                    (first[1], second[1])
                    for first, second in slurs
                    if first[0] == measure and second[0] == measure + 1
                ],
                bound_out=[
                    (here, there)
                    for here, own in enumerate(groups_of[measure])
                    for there, theirs in enumerate(
                        groups_of[measure + 1] if measure + 1 < len(notes) else []
                    )
                    if own & theirs
                ],
            )
        )
    return result


def input_of_measure(
    *,
    strands: Sequence[Strand],
    starts: Sequence[Fraction],
    rests: Sequence[tuple[int, int, Fraction, Fraction, float]],
    ties: Sequence[tuple[int, int]],
    ties_out: Sequence[tuple[int, int]],
    length: Fraction,
    slurs: Sequence[tuple[int, int]] = (),
    slurs_out: Sequence[tuple[int, int]] = (),
    bound_out: Sequence[tuple[int, int]] = (),
) -> MeasureInput:
    """A measure as the seating needs it, from its strands of both staves. ``starts`` are those of
    its notes; ``rests`` all its rests as (number, staff, start, end, height); ``ties`` the notes a
    tie joins inside the measure, ``ties_out`` those it joins to the next measure, as (note here,
    note there), ``slurs`` and ``slurs_out`` the same of phrasing slurs, ``bound_out`` the notes a
    beam or a tuplet goes on to in the next measure. A strand is alone when nothing else of its
    staff sounds while it does."""
    hosted: set[int] = {number for strand in strands for number in strand.rests}
    own: list[Strand] = sorted(strands, key=lambda strand: (strand.start, -strand.pitch))
    for strand in own:
        strand.alone = not any(
            other is not strand
            and other.staff == strand.staff
            and other.start < strand.end
            and strand.start < other.end
            for other in own
        )
    of_note: dict[int, int] = {
        number: place for place, strand in enumerate(own) for number in strand.notes
    }
    # the notes of the last chord of each strand
    last_notes: list[set[int]] = [
        {
            number
            for number in strand.notes
            if starts[number] == max(chord.start for chord in strand.chords)
        }
        for strand in own
    ]
    return MeasureInput(
        strands=own,
        rests=[rest for rest in rests if rest[0] not in hosted],
        ties=[
            (of_note[first], of_note[second])
            for first, second in ties
            if first in of_note and second in of_note and of_note[first] != of_note[second]
        ],
        ties_out=[
            frozenset(second for first, second in ties_out if first in last_notes[place])
            for place in range(len(own))
        ],
        length=length,
        slurs=[
            (of_note[first], of_note[second])
            for first, second in slurs
            if first in of_note and second in of_note and of_note[first] != of_note[second]
        ],
        slurs_out=[
            frozenset(second for first, second in slurs_out if first in own[place].notes)
            for place in range(len(own))
        ],
        bound_out=[
            frozenset(second for first, second in bound_out if first in own[place].notes)
            for place in range(len(own))
        ],
    )
