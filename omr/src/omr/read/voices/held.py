"""What a voice holds as it goes through the piece: its last chord, when it fell silent and what it
has done so far, and the settings that weigh that history."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise

from omr.read.voices.strands import Chord, Strand

_RECENT: int = 32


@dataclass(frozen=True, slots=True)
class History:
    """The settings of the features that look back over a voice and the piece: how many measures
    count as recent, how many notes a voice holds before its leaps weigh fully, how many notes of
    the common figure a voice's usual leap (and the piece's share of changes of staff) is pulled
    toward, by how much the best seating of a measure must lead for the piece to learn from it,
    the usual share of a voice's steps that go over to the other staff (what a voice is held to
    before it has shown its own), and how often a voice turns its stem before it has done so."""

    window: int = 1
    settled: int = 8
    pull: int = 8
    confident: float = 1.0
    changes: float = 0.01
    turns: float = 0.1
    # the wait grows with the log of the silent measures (else with their number); a voice begun
    # afresh costs while an end fell silent at most ``recent`` measures ago; the usual share of a
    # voice's steps that come back after a measure or more of silence
    saturated: bool = True
    recent: int = 2
    returns: float = 0.01


# the settings and the habits a seating takes when none are given
HISTORY: History = History()


@dataclass(frozen=True, slots=True)
class VoiceEnd:
    """What a voice held last: the pitch, length and size of its last chord, its stem and when it
    fell silent, in quarter notes from the barline of the measure being seated (below 0 for an
    earlier one). ``number`` is the voice it was written as, 0 for none yet; ``ties`` the notes of
    the next measure its last chord is tied to; ``staff`` the one its last strand stands on;
    ``line`` the line of the piece the voice is part of, kept over the barlines."""

    pitch: float
    length: Fraction
    size: int
    up: bool | None
    silent_from: Fraction
    number: int = 0
    ties: frozenset[int] = frozenset()
    staff: int = 0
    line: int = 0
    # what the voice has done so far: its notes, the semitones of its leaps and their number, and
    # its recent chords as (start, pitch), the start counted like ``silent_from``
    notes: int = 0
    leaps: float = 0.0
    steps: int = 0
    recent: tuple[tuple[Fraction, float], ...] = ()
    # the notes of the next measure a phrasing slur from the voice's last strand reaches
    slurs: frozenset[int] = frozenset()
    # the notes of the next measure the beam or tuplet of the voice's last strand goes on to
    bound: frozenset[int] = frozenset()
    # of its strands that went on from an earlier one: how many, how many of them on the other
    # staff, how many had a stem after a stem, and how many of those turned it
    goes: int = 0
    changes: int = 0
    stemmed: int = 0
    turns: int = 0
    # of those goings on, how many came after a measure or more of silence
    returns: int = 0
    # the lowest and highest note of the voice's last chord
    low: float = 0.0
    high: float = 0.0


def end_of(*, strand: Strand, before: VoiceEnd | None, returned: bool = False) -> VoiceEnd:
    """What a voice holds last once ``strand`` is in it, after holding ``before``; ``returned``
    when the strand comes after a measure or more of the voice's silence."""
    last: Chord = max(strand.chords, key=lambda chord: chord.start)
    pitches: list[float] = [chord.pitch for chord in strand.chords]
    steps: list[float] = [abs(after - then) for then, after in pairwise(pitches)]
    if before is not None:
        steps.append(abs(pitches[0] - before.pitch))
    # the stems of the voice's last chord and of the strand, when both have one
    stems: tuple[bool, bool] | None = (
        (before.up, strand.up)
        if before is not None and before.up is not None and strand.up is not None
        else None
    )
    return VoiceEnd(
        pitch=last.pitch,
        length=last.end - last.start,
        size=last.size,
        up=strand.up,
        silent_from=strand.end,
        staff=strand.staff,
        notes=len(strand.notes) + (0 if before is None else before.notes),
        leaps=sum(steps) + (0.0 if before is None else before.leaps),
        steps=len(steps) + (0 if before is None else before.steps),
        recent=(
            *(() if before is None else before.recent),
            *((chord.start, chord.pitch) for chord in strand.chords),
        )[-_RECENT:],
        goes=0 if before is None else before.goes + 1,
        changes=0 if before is None else before.changes + (strand.staff != before.staff),
        stemmed=0 if before is None else before.stemmed + (stems is not None),
        turns=0 if before is None else before.turns + (stems is not None and stems[0] != stems[1]),
        returns=0 if before is None else before.returns + returned,
        low=last.low,
        high=last.high,
    )
