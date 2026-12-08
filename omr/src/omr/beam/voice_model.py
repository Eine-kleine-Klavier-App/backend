"""How well a seating of a measure groups its notes into voices: a weighted sum of a few things
read from the notes alone; no voice number enters. Most are counted as each strand goes into its
voice, against what that voice held last and what it has done so far; the rests and how full the
voices are are counted once the whole measure is seated. ``train_voices`` learns the weights."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from omr.read.voices.held import History, VoiceEnd
from omr.read.voices.strands import Chord, Strand

FEATURES: tuple[str, ...] = (
    "the stem turns from the voice's last chord, with something sounding against the strand",
    "the stem turns from the voice's last chord, with nothing sounding against the strand",
    "octaves of the leap from the voice's last chord",
    "notes the chord holds more or fewer than the voice's last, with something against it",
    "the chord holds another number of notes than the voice's last, with nothing against it",
    "the length differs from the voice's last chord, with something sounding against the strand",
    "the length differs from the voice's last chord, with nothing sounding against the strand",
    "the wait since the voice last sounded, in measures",
    "two voices sounding at once cross",
    "a voice starts afresh while an earlier voice's end is left",
    "unseen rests the seating needs",
    "visible rests that find no silent voice",
    "the voice goes over to the other staff",
    "octaves of the leap with which the voice goes over to the other staff",
    "octaves between the strand and the voice's mean pitch over its recent measures",
    "phrasing slurs that join the strand to another voice",
    "octaves of the leap from the voice's last chord, as the voice has grown",
    "the length differs from the voice's last chord, as the voice has grown",
    "staves where no voice is filled to the end by what is printed",
    "octaves the leap goes past the voice's usual leap",
    "the voice goes over to the other staff, as seldom as the piece does",
    "octaves of the leap from the voice's last chord, as short as the two are",
    "octaves between a stemless note and the chord it joins",
    "a stemless note joins a chord of the other staff",
    "the voice goes over to the other staff, as seldom as it does, as it has grown",
    "the stem turns from the voice's last chord, as seldom as the voice turns, as it has grown",
    "voices of the measure beyond the fewest it needs",
    "the wait since the voice last sounded, as seldom as the voice falls silent, as it has grown",
    "octaves the chord's span differs from the voice's last, with something against it",
    "a voice begins that goes on from no earlier voice's end",
    "how lately the latest end left fell silent, as a voice begins afresh",
)
# the rule of thumb until weights are learned: the stem first, then the leap and crossing
WEIGHTS: tuple[float, ...] = (
    -2.0,
    -0.5,
    -1.0,
    0.0,
    -0.5,
    -0.5,
    0.0,
    -0.5,
    -1.0,
    -1.0,
    -0.5,
    -1.0,
    -0.5,
    -1.0,
    -1.0,
    -1.0,
    -0.5,
    -0.3,
    -0.5,
    0.0,
    0.0,
    -0.5,
    -1.0,
    -1.0,
    0.0,
    0.0,
    -3.0,
    0.0,
    0.0,
    0.0,
    0.0,
)
# what a broken hard rule costs: more than any weighing can make up for
BROKEN: float = -1000.0
_UNSEEN: int = 10
_HOMELESS: int = 11
_UNFILLED: int = 18
_EXTRA: int = 26
# the voice's usual leap before it has leapt, in semitones, and the chords of its history kept
_USUAL_LEAP: float = 3.0


@dataclass(frozen=True, slots=True)
class Habits:
    """What the piece has done so far, from its confident measures: of the strand-to-strand steps of
    its voices (from the end a voice went on from to its first strand, and on), how many went over
    to the other staff."""

    crossings: int = 0
    goings: int = 0


NO_HABITS: Habits = Habits()


@dataclass(frozen=True, slots=True)
class Against:
    """A voice sounding when a strand starts in another: its pitch then and its pitch just before
    (None when it holds nothing before)."""

    pitch: float
    before: float | None


def step_features(
    *,
    strand: Strand,
    last: VoiceEnd | None,
    afresh: bool,
    fresh: float,
    against: Sequence[Against],
    length: Fraction,
    apart: int,
    history: History,
    habits: Habits,
) -> list[float]:
    """The features of putting ``strand`` into a voice whose last chord is ``last`` (None when the
    voice begins with it); ``afresh`` when the voice continues no earlier voice's end though one is
    left, and ``fresh`` how lately the latest such end fell silent: 1 at the barline, 1/2 a measure
    before it, 1/4 three measures before; ``against`` the other voices sounding when it starts;
    ``apart`` the phrasing slurs that join it to another voice."""
    total: list[float] = [0.0] * len(FEATURES)
    first: Chord = strand.chords[0]
    total[15] += apart
    if last is not None:
        leap: float = abs(first.pitch - last.pitch)
        # how far the voice has grown, from nothing to fully
        grown: float = min(1.0, last.notes / history.settled)
        if strand.up is not None and last.up is not None and strand.up != last.up:
            total[1 if strand.alone else 0] += 1
            total[25] += (
                1 - (last.turns + history.pull * history.turns) / (last.stemmed + history.pull)
            ) * grown
        total[2] += leap / 12
        total[16] += grown * leap / 12
        # a sixteenth or shorter weighs fully, longer notes less: their leaps are more usual
        shorter: float = float(min(last.length, first.end - first.start))
        total[21] += min(1.0, 0.25 / max(shorter, 1e-9)) * leap / 12
        if strand.alone:
            total[4] += first.size != last.size
        else:
            total[3] += abs(first.size - last.size)
            total[28] += abs((first.high - first.low) - (last.high - last.low)) / 12
        if first.end - first.start != last.length:
            total[6 if strand.alone else 5] += 1
            total[17] += grown
        silent: float = float((strand.start - last.silent_from) / length)
        # a strand read to start before the voice's last chord ends waits nothing
        waited: float = math.log2(1 + max(0.0, silent)) if history.saturated else silent
        total[7] += waited
        # the voice's own habit of falling silent against the usual share
        quiet: float = (last.returns + history.pull * history.returns) / (last.goes + history.pull)
        total[27] += waited * max(0.0, 1 - quiet / history.returns) * grown
        if strand.staff != last.staff:
            total[12] += 1
            total[13] += leap / 12
            # the piece's habit and the voice's own against the usual share of changes: a cost
            # where they change staff less often than usual, held to more firmly as they form
            piece: float = (habits.crossings + history.pull * history.changes) / (
                habits.goings + history.pull
            )
            own: float = (last.changes + history.pull * history.changes) / (
                last.goes + history.pull
            )
            total[20] += max(0.0, 1 - piece / history.changes) * min(
                1.0, habits.goings / history.settled
            )
            total[24] += max(0.0, 1 - own / history.changes) * grown
        recent: list[float] = [
            pitch for start, pitch in last.recent if start >= strand.start - history.window * length
        ]
        if recent:
            total[14] += abs(first.pitch - sum(recent) / len(recent)) / 12
        usual: float = (_USUAL_LEAP * history.pull + last.leaps) / (history.pull + last.steps)
        total[19] += grown * max(0.0, leap - usual) / 12
    total[9] += afresh
    total[29] += last is None
    total[30] += fresh
    for other in against:
        if (
            last is not None
            and other.before is not None
            and last.pitch != other.before
            and first.pitch != other.pitch
        ):
            total[8] += (last.pitch > other.before) != (first.pitch > other.pitch)
    return total


def end_features(*, unseen: int, homeless: int, unfilled: int, extra: int) -> list[float]:
    """The features of the measure as a whole, once its rests are placed; ``extra`` the voices
    it opened beyond the fewest it needs."""
    total: list[float] = [0.0] * len(FEATURES)
    total[_UNSEEN] = unseen
    total[_HOMELESS] = homeless
    total[_UNFILLED] = unfilled
    total[_EXTRA] = extra
    return total
