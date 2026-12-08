"""Which voice each note and rest of a measure belongs to, once its start is known.

Each measure is seated as a whole, both staves together: a voice is not bound to a staff. Its
strands, a chord or the chords of a beam or a tuplet, go in the order they start each into a voice
that is free by then; each staff gives at most as many voices as it has strands sounding at once.
A tie keeps its two notes in one voice, across the barline too; a broken rule costs more than any
weighing, so a measure always gets an answer and is marked doubtful when its best one breaks a
rule. ``voice_model`` weighs the rest, against what each voice held last, also before the barline:
a voice may go on from where an earlier one ended. The rests are placed after the notes, in a
voice of their staff silent all their time. Numbers are given last, for the output: a voice is
numbered on the staff that holds most of its notes in the measure, from 1 on the upper staff and
from 5 on the lower one as MusicXML does, by height, the upper voice first, unless a tie from the
measure before keeps one."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import pairwise

from omr.beam.voice_model import (
    BROKEN,
    NO_HABITS,
    WEIGHTS,
    Against,
    Habits,
    end_features,
    step_features,
)
from omr.read.rules.links import Links
from omr.read.rules.notes import MeasureNotes
from omr.read.rules.timing import MeasureTimes
from omr.read.voices.held import HISTORY, History, VoiceEnd, end_of
from omr.read.voices.measure_voices import (
    VOICES_PER_STAFF,
    MeasureVoices,
    give_number,
    numbers_of,
    place_rests,
    unseen_rests,
    voice_count,
)
from omr.read.voices.strands import Chord, MeasureInput, Strand, measure_inputs_of

# how many seatings of a measure are kept from strand to strand
WIDTH: int = 64


# the ends of voices kept from measure to measure
_ENDS_KEPT: int = 2 * VOICES_PER_STAFF


@dataclass(slots=True)
class VoiceEnds:
    """The ends of the voices so far, of both staves, the most recent first; they go on from
    measure to measure and from page to page."""

    ends: list[VoiceEnd] = field(default_factory=list)
    # the lines of the piece begun so far
    lines: int = 0
    # of the voices that went on in confident measures: those that went over to the other staff,
    # and all
    crossings: int = 0
    goings: int = 0


@dataclass(slots=True)
class Seating:
    """A seating of a measure, or the start of one. ``voice_of`` is the voice of each
    strand, -1 for one left out; ``continued`` the end each voice goes on from, None for one begun
    afresh; ``rest_voice`` the voice of each rest of the measure, once they are placed."""

    voice_of: list[int]
    lasts: list[VoiceEnd]
    # of each voice: its latest strand and what it held before that strand
    current: list[int]
    before: list[VoiceEnd | None]
    continued: list[int | None]
    features: list[float]
    broken: int = 0
    rest_voice: list[int] = field(default_factory=list)
    score: float = 0.0


# the best seating of a measure, the number of each of its voices and the line of the piece each
# voice is part of
SeatedMeasure = tuple[Seating, list[int], list[int]]


def _against(
    *, seating: Seating, strands: Sequence[Strand], voice: int, at: Fraction
) -> list[Against]:
    """The voices other than ``voice`` sounding at ``at``."""
    found: list[Against] = []
    for other, latest in enumerate(seating.current):
        if other == voice or latest < 0:
            continue
        strand: Strand = strands[latest]
        if not strand.start <= at < strand.end:
            continue
        sounding_chords: list[Chord] = [chord for chord in strand.chords if chord.start <= at]
        before: VoiceEnd | None = seating.before[other]
        found.append(
            Against(
                pitch=sounding_chords[-1].pitch,
                before=(
                    sounding_chords[-2].pitch
                    if len(sounding_chords) > 1
                    else None
                    if before is None
                    else before.pitch
                ),
            )
        )
    return found


def _put(
    *,
    seating: Seating,
    measure: MeasureInput,
    ends: Sequence[VoiceEnd],
    place: int,
    voice: int,
    continued: int | None,
    broken: int,
    weights: Sequence[float],
    history: History,
    habits: Habits,
) -> Seating:
    """``seating`` with strand ``place`` in ``voice``; a new voice when it is the next one, going on
    from ``ends[continued]`` or begun afresh."""
    strand: Strand = measure.strands[place]
    grown: Seating = replace(
        seating,
        voice_of=[*seating.voice_of],
        lasts=[*seating.lasts],
        current=[*seating.current],
        before=[*seating.before],
        continued=[*seating.continued],
        features=[*seating.features],
        broken=seating.broken + broken,
    )
    if voice < len(grown.lasts) and measure.strands[grown.current[voice]].start == strand.start:
        # a stemless note joining the chord its voice holds: one chord of both
        partner: Strand = measure.strands[grown.current[voice]]
        held_end: VoiceEnd = grown.lasts[voice]
        grown.lasts[voice] = replace(
            held_end,
            pitch=(held_end.pitch * held_end.size + strand.chords[0].pitch) / (held_end.size + 1),
            size=held_end.size + 1,
            notes=held_end.notes + len(strand.notes),
            low=min(held_end.low, strand.chords[0].low),
            high=max(held_end.high, strand.chords[0].high),
        )
        joined: list[float] = [0.0] * len(grown.features)
        joined[22] = abs(strand.chords[0].pitch - held_end.pitch) / 12
        joined[23] = float(strand.staff != partner.staff)
        grown.features = [have + more for have, more in zip(grown.features, joined, strict=True)]
        grown.voice_of[place] = voice
        grown.score = (
            sum(weight * value for weight, value in zip(weights, grown.features, strict=True))
            + BROKEN * grown.broken
        )
        return grown
    last: VoiceEnd | None
    if voice == len(grown.lasts):
        last = None if continued is None else ends[continued]
        # an end left that fell silent lately: begun afresh, the voice passes it by
        taken: set[int] = {number for number in grown.continued if number is not None}
        left: bool = any(
            number not in taken and end.silent_from >= -history.recent * measure.length
            for number, end in enumerate(ends)
        )
        # how lately the latest end left fell silent, for a voice begun afresh
        fresh: float = (
            max(
                (
                    1 / (1 + max(0.0, float(-end.silent_from / measure.length)))
                    for number, end in enumerate(ends)
                    if number not in taken
                ),
                default=0.0,
            )
            if continued is None
            else 0.0
        )
        grown.lasts.append(
            end_of(
                strand=strand,
                before=last,
                returned=last is not None and strand.start - last.silent_from >= measure.length,
            )
        )
        grown.current.append(place)
        grown.before.append(last)
        grown.continued.append(continued)
        afresh: bool = continued is None and left
    else:
        last = grown.lasts[voice]
        grown.lasts[voice] = end_of(
            strand=strand,
            before=last,
            returned=strand.start - last.silent_from >= measure.length,
        )
        grown.before[voice] = last
        grown.current[voice] = place
        afresh = False
        fresh = 0.0
    # the phrasing slurs that join the strand to an earlier strand of another voice, here or over
    # the barline from an end another voice went on from
    holds: int | None = grown.continued[voice]
    apart: int = sum(
        seating.voice_of[first] >= 0 and seating.voice_of[first] != voice
        for first, second in measure.slurs
        if second == place
    ) + sum(
        bool(end.slurs & frozenset(strand.notes)) and number != holds
        for number, end in enumerate(ends)
    )
    added: list[float] = step_features(
        strand=strand,
        last=last,
        afresh=afresh,
        fresh=fresh,
        against=_against(seating=seating, strands=measure.strands, voice=voice, at=strand.start),
        length=measure.length,
        apart=apart,
        history=history,
        habits=habits,
    )
    grown.features = [have + more for have, more in zip(grown.features, added, strict=True)]
    grown.voice_of[place] = voice
    grown.score = (
        sum(weight * value for weight, value in zip(weights, grown.features, strict=True))
        + BROKEN * grown.broken
    )
    return grown


def _grown(
    *,
    seating: Seating,
    measure: MeasureInput,
    ends: Sequence[VoiceEnd],
    place: int,
    count: int,
    weights: Sequence[float],
    truth: Sequence[int | None] | None,
    history: History,
    habits: Habits,
) -> list[Seating]:
    """Every way to put strand ``place`` into a voice of ``seating``. With ``truth``, the group of
    each strand, only the ways that keep the groups apart and together."""
    strand: Strand = measure.strands[place]
    # the voice a tie in the measure keeps the strand in, and the end a tie, a beam or a tuplet
    # over the barline does
    tied_voice: int | None = next(
        (seating.voice_of[first] for first, second in measure.ties if second == place),
        None,
    )
    tied_end: int | None = next(
        (
            number
            for number, end in enumerate(ends)
            if (end.ties | end.bound) & frozenset(strand.notes)
        ),
        None,
    )
    taken: set[int] = {number for number in seating.continued if number is not None}
    # (voice, end continued, rules broken)
    ways: list[tuple[int, int | None, int]] = []
    for voice, latest in enumerate(seating.current):
        holding: Strand = measure.strands[latest]
        # a stemless note may join a stemless chord that starts with it and is as long
        joins: bool = (
            strand.up is None
            and holding.up is None
            and len(strand.chords) == len(holding.chords) == 1
            and holding.start == strand.start
            and holding.end == strand.end
        )
        if holding.end <= strand.start or joins:
            ways.append(
                (
                    voice,
                    None,
                    int(tied_voice is not None and tied_voice != voice)
                    # a tie from the measure before keeps a joining note in the voice that went
                    # on from the tied end
                    + int(tied_end is not None and seating.continued[voice] != tied_end),
                )
            )
    if len(seating.lasts) < count:
        for continued in (None, *(number for number in range(len(ends)) if number not in taken)):
            ways.append(
                (
                    len(seating.lasts),
                    continued,
                    int(tied_voice is not None)
                    + int(tied_end is not None and tied_end != continued),
                )
            )
    if truth is not None and truth[place] is not None:
        # the groups each voice holds so far
        groups: list[set[int | None]] = [set() for _ in seating.lasts]
        for other, held in enumerate(seating.voice_of):
            if held >= 0:
                groups[held].add(truth[other])
        holder: int | None = next(
            (voice for voice, own in enumerate(groups) if truth[place] in own), None
        )
        ways = [
            way
            for way in ways
            if way[0] == holder
            or (holder is None and (way[0] == len(seating.lasts) or groups[way[0]] <= {None}))
        ]
    if not ways:
        left_out: Seating = replace(
            seating, voice_of=[*seating.voice_of], broken=seating.broken + 1
        )
        left_out.voice_of[place] = -1
        left_out.score += BROKEN
        return [left_out] if truth is None else []
    return [
        _put(
            seating=seating,
            measure=measure,
            ends=ends,
            place=place,
            voice=voice,
            continued=continued,
            broken=broken,
            weights=weights,
            history=history,
            habits=habits,
        )
        for voice, continued, broken in ways
    ]


def seat(
    *,
    measure: MeasureInput,
    ends: Sequence[VoiceEnd],
    weights: Sequence[float] = WEIGHTS,
    width: int = WIDTH,
    truth: Sequence[int | None] | None = None,
    history: History = HISTORY,
    habits: Habits = NO_HABITS,
) -> list[Seating]:
    """The best seatings of a measure, the best first, with its rests placed. A measure may open
    as many voices as both staves hold; a voice beyond the fewest it needs costs. With ``truth``,
    the group of each strand, only those that keep the groups."""
    count: int = 2 * VOICES_PER_STAFF
    fewest: int = voice_count(strands=measure.strands)
    seatings: list[Seating] = [
        Seating(
            voice_of=[-1] * len(measure.strands),
            lasts=[],
            current=[],
            before=[],
            continued=[],
            features=[0.0] * len(weights),
        )
    ]
    for place in range(len(measure.strands)):
        seatings = sorted(
            (
                grown
                for seating in seatings
                for grown in _grown(
                    seating=seating,
                    measure=measure,
                    ends=ends,
                    place=place,
                    count=count,
                    weights=weights,
                    truth=truth,
                    history=history,
                    habits=habits,
                )
            ),
            key=lambda seating: -seating.score,
        )[:width]
    for seating in seatings:
        seating.rest_voice, homeless = place_rests(measure=measure, voice_of=seating.voice_of)
        unseen, unfilled = unseen_rests(
            measure=measure, voice_of=seating.voice_of, rest_voice=seating.rest_voice
        )
        added: list[float] = end_features(
            unseen=unseen,
            homeless=homeless,
            unfilled=unfilled,
            extra=max(0, len(seating.lasts) - fewest),
        )
        seating.features = [have + more for have, more in zip(seating.features, added, strict=True)]
        seating.score = (
            sum(weight * value for weight, value in zip(weights, seating.features, strict=True))
            + BROKEN * seating.broken
        )
    return sorted(seatings, key=lambda seating: -seating.score)


def seating_numbers(
    *, measure: MeasureInput, seating: Seating, ends: Sequence[VoiceEnd]
) -> list[int]:
    """The number of each voice of the seating, as ``numbers_of`` gives them; a voice that holds
    the end of a tie from the measure before takes the number of the voice the tie starts in."""
    numbers: list[int] = numbers_of(
        measure=measure, voice_of=seating.voice_of, rest_voice=seating.rest_voice
    )
    for voice, continued in enumerate(seating.continued):
        if continued is None:
            continue
        end: VoiceEnd = ends[continued]
        tied: bool = any(
            end.ties & frozenset(strand.notes)
            for strand, held in zip(measure.strands, seating.voice_of, strict=True)
            if held == voice
        )
        if tied:
            give_number(numbers=numbers, voice=voice, number=end.number)
    return numbers


def ends_after(
    *,
    measure: MeasureInput,
    seating: Seating,
    ends: Sequence[VoiceEnd],
    numbers: Sequence[int],
    lines: Sequence[int] | None = None,
) -> list[VoiceEnd]:
    """The voice ends to seat the next measure against: those of this measure's voices and the
    earlier ones none of them went on from, the most recent first, as of the next measure.
    ``lines`` are those of the voices of the seating, when they are followed."""
    fresh: list[VoiceEnd] = []
    for voice, latest in enumerate(seating.current):
        end: VoiceEnd = seating.lasts[voice]
        # the voice's strands that end with it: its latest, and stemless notes joined to it
        members: list[int] = [
            place
            for place, held in enumerate(seating.voice_of)
            if held == voice and measure.strands[place].end == measure.strands[latest].end
        ]
        fresh.append(
            replace(
                end,
                silent_from=end.silent_from - measure.length,
                number=numbers[voice],
                ties=frozenset().union(*(measure.ties_out[place] for place in members)),
                bound=frozenset().union(*(measure.bound_out[place] for place in members))
                if measure.bound_out
                else frozenset(),
                line=0 if lines is None else lines[voice],
                recent=tuple((start - measure.length, pitch) for start, pitch in end.recent),
                slurs=frozenset().union(*(measure.slurs_out[place] for place in members))
                if measure.slurs_out
                else frozenset(),
            )
        )
    taken: set[int] = {number for number in seating.continued if number is not None}
    older: list[VoiceEnd] = [
        replace(
            end,
            silent_from=end.silent_from - measure.length,
            ties=frozenset(),
            slurs=frozenset(),
            bound=frozenset(),
            recent=tuple((start - measure.length, pitch) for start, pitch in end.recent),
        )
        for number, end in enumerate(ends)
        if number not in taken
    ]
    return sorted([*fresh, *older], key=lambda end: -end.silent_from)[:_ENDS_KEPT]


def staff_steps(
    *, measure: MeasureInput, seating: Seating, ends: Sequence[VoiceEnd]
) -> tuple[int, int]:
    """The strand-to-strand steps of the seating's voices, from the end a voice goes on from to its
    first strand and on, and how many of them go over to the other staff."""
    steps: int = 0
    changes: int = 0
    for voice, continued in enumerate(seating.continued):
        staves: list[int] = [] if continued is None else [ends[continued].staff]
        staves.extend(
            strand.staff
            for strand, held in sorted(
                zip(measure.strands, seating.voice_of, strict=True),
                key=lambda pair: pair[0].start,
            )
            if held == voice
        )
        for then, after in pairwise(staves):
            steps += 1
            changes += then != after
    return steps, changes


def seat_measures(
    *,
    measures: Sequence[MeasureInput],
    ends: VoiceEnds,
    weights: Sequence[float] = WEIGHTS,
    width: int = WIDTH,
    history: History = HISTORY,
    paths: int = 1,
    lag: int = 0,
) -> list[SeatedMeasure]:
    """The best seating of each measure, in order, with the numbers of its voices. ``ends`` are
    those of the voices before the first measure, and become those after the last; a measure
    whose best seating leads the next by ``history.confident`` adds to the piece's habits.
    With ``paths`` above 1, that many chains of seatings live on, each going on with its
    ``paths`` best seatings of the next measure, the best by their summed score kept; a measure
    is settled ``lag`` measures later, when the best chain then wins it."""
    # a chain: its summed score, the ends it leads to, and its seated measures
    live: list[tuple[float, VoiceEnds, list[SeatedMeasure]]] = [(0.0, ends, [])]
    for index, measure in enumerate(measures):
        grown: list[tuple[float, VoiceEnds, list[SeatedMeasure]]] = []
        for score, own, seated in live:
            before: list[VoiceEnd] = own.ends
            found: list[Seating] = seat(
                measure=measure,
                ends=before,
                weights=weights,
                width=width,
                history=history,
                habits=Habits(crossings=own.crossings, goings=own.goings),
            )
            for rank, seating in enumerate(found[:paths]):
                after: VoiceEnds = replace(own, ends=list(before))
                if rank == 0 and (
                    len(found) == 1 or seating.score - found[1].score >= history.confident
                ):
                    steps, changes = staff_steps(measure=measure, seating=seating, ends=before)
                    after.goings += steps
                    after.crossings += changes
                numbers: list[int] = seating_numbers(measure=measure, seating=seating, ends=before)
                # a voice is part of the line of the end it goes on from, or begins one
                lines: list[int] = []
                for continued in seating.continued:
                    if continued is None:
                        after.lines += 1
                        lines.append(after.lines)
                    else:
                        lines.append(before[continued].line)
                after.ends = ends_after(
                    measure=measure, seating=seating, ends=before, numbers=numbers, lines=lines
                )
                grown.append((score + seating.score, after, [*seated, (seating, numbers, lines)]))
        live = sorted(grown, key=lambda chain: -chain[0])[:paths]
        settled: int = index - lag
        if paths > 1 and settled >= 0:
            lead: SeatedMeasure = live[0][2][settled]
            live = [
                chain
                for chain in live
                if chain[2][settled][0].voice_of == lead[0].voice_of
                and chain[2][settled][2] == lead[2]
            ]
    _, best, result = live[0]
    ends.ends, ends.lines, ends.crossings, ends.goings = (
        best.ends,
        best.lines,
        best.crossings,
        best.goings,
    )
    return result


def assign_voices(
    *,
    links: Links,
    notes: Sequence[MeasureNotes],
    times: Sequence[MeasureTimes],
    lengths: Sequence[Fraction],
    ends: VoiceEnds,
    weights: Sequence[float] = WEIGHTS,
    width: int = WIDTH,
    history: History = HISTORY,
) -> list[MeasureVoices]:
    """The voices of each measure of one page; ``lengths`` are the measures' in quarter notes.
    ``ends`` are those of the voices before the page, and become those after it."""
    measures: list[MeasureInput] = measure_inputs_of(
        links=links, notes=notes, times=times, lengths=lengths
    )
    result: list[MeasureVoices] = []
    for read, measure, (best, numbers, lines) in zip(
        notes,
        measures,
        seat_measures(measures=measures, ends=ends, weights=weights, width=width, history=history),
        strict=True,
    ):
        note_voices: list[int] = [0] * len(read.notes)
        note_lines: list[int] = [0] * len(read.notes)
        rest_voices: list[int] = [0] * len(read.rests)
        doubtful: bool = best.broken > 0 or any(
            later.start < earlier.end
            for strand in measure.strands
            for earlier, later in zip(strand.chords, strand.chords[1:], strict=False)
        )
        for strand, voice in zip(measure.strands, best.voice_of, strict=True):
            for number in strand.notes:
                note_voices[number] = 0 if voice < 0 else numbers[voice]
                note_lines[number] = 0 if voice < 0 else lines[voice]
            for number in strand.rests:
                rest_voices[number] = 0 if voice < 0 else numbers[voice]
        for (number, *_), voice in zip(measure.rests, best.rest_voice, strict=True):
            rest_voices[number] = 0 if voice < 0 else numbers[voice]
        result.append(
            MeasureVoices(tuple(note_voices), tuple(rest_voices), doubtful, tuple(note_lines))
        )
    return result
