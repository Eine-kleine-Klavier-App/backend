"""The voices of one measure once they are found: the fewest it needs, its rests placed in them, the
gaps no printed rest fills, and the numbers MusicXML writes them as."""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from omr.read.voices.strands import MeasureInput, Strand

VOICES_PER_STAFF: int = 4


_FIRST_VOICE: tuple[int, int] = (1, 5)


@dataclass(frozen=True, slots=True)
class MeasureVoices:
    """The voice of each note and rest, in their order; 0 where no voice is left for it.
    ``doubtful`` when the seating breaks a rule or a strand overlaps itself."""

    notes: tuple[int, ...]
    rests: tuple[int, ...]
    doubtful: bool = False
    # the line of the piece each note's voice is part of, 0 for none
    note_lines: tuple[int, ...] = ()


def voice_count(*, strands: Sequence[Strand]) -> int:
    """The fewest voices a measure needs: the most of its strands sounding at once, over both
    staves; stemless notes of a staff that start and end together count as one, as they may
    join."""
    most: int = 0
    for strand in strands:
        sounding: list[Strand] = [
            other for other in strands if other.start <= strand.start < other.end
        ]
        joinable: set[tuple[Fraction, Fraction, int]] = {
            (other.start, other.end, other.staff)
            for other in sounding
            if other.up is None and len(other.chords) == 1
        }
        most = max(
            most,
            sum(not (other.up is None and len(other.chords) == 1) for other in sounding)
            + len(joinable),
        )
    return most


def place_rests(*, measure: MeasureInput, voice_of: Sequence[int]) -> tuple[list[int], int]:
    """The voice of each rest of the measure, -1 where none is left, and how many found no silent
    voice. A rest goes to a voice of its staff (the one holding most of the voice's notes) silent
    all its time: the upper of them when it stands above the middle line, the lower otherwise;
    with none, a voice of its own while its staff has room."""
    voices: int = max(voice_of, default=-1) + 1
    held: list[list[tuple[Fraction, Fraction]]] = [[] for _ in range(voices)]
    pitches: list[list[float]] = [[] for _ in range(voices)]
    staves: list[list[int]] = [[] for _ in range(voices)]
    for strand, voice in zip(measure.strands, voice_of, strict=True):
        if voice < 0:
            continue
        held[voice].extend((chord.start, chord.end) for chord in strand.chords)
        held[voice].extend(strand.rest_spans)
        pitches[voice].extend(chord.pitch for chord in strand.chords)
        staves[voice].extend([strand.staff] * len(strand.notes))
    heights: list[float] = [sum(own) / len(own) if own else 0.0 for own in pitches]
    home: list[int] = [max((0, 1), key=own.count) for own in staves]
    placed: list[int] = [-1] * len(measure.rests)
    homeless: int = 0
    for place, (_, staff, start, end, height) in sorted(
        enumerate(measure.rests), key=lambda item: (item[1][2], -item[1][4])
    ):
        silent: list[int] = sorted(
            (
                voice
                for voice in range(len(held))
                if home[voice] == staff
                and all(stop <= start or begin >= end for begin, stop in held[voice])
            ),
            key=lambda voice: -heights[voice],
        )
        if silent:
            chosen: int = silent[0] if height >= 0 else silent[-1]
        else:
            homeless += any(own == staff for own in home[:voices])
            if home.count(staff) >= VOICES_PER_STAFF:
                continue
            chosen = len(held)
            held.append([])
            heights.append(height)
            home.append(staff)
        held[chosen].append((start, end))
        placed[place] = chosen
    return placed, homeless


def unseen_rests(
    *, measure: MeasureInput, voice_of: Sequence[int], rest_voice: Sequence[int]
) -> tuple[int, int]:
    """How many gaps of the voices the score has to fill with rests it does not draw, and how many
    staves have no voice (of those holding most of their notes there) filled to the end by what
    is printed."""
    spans: dict[int, list[tuple[Fraction, Fraction]]] = {}
    staves: dict[int, list[int]] = {}
    for strand, voice in zip(measure.strands, voice_of, strict=True):
        if voice >= 0:
            spans.setdefault(voice, []).extend(
                [(chord.start, chord.end) for chord in strand.chords] + strand.rest_spans
            )
            staves.setdefault(voice, []).extend([strand.staff] * len(strand.notes))
    for (_, staff, start, end, _), voice in zip(measure.rests, rest_voice, strict=True):
        if voice >= 0:
            spans.setdefault(voice, []).append((start, end))
            staves.setdefault(voice, []).append(staff)
    gaps: int = 0
    filled: set[int] = set()
    for voice, own in spans.items():
        holes: int = 0
        reached: Fraction = Fraction(0)
        for start, end in sorted(own):
            holes += start > reached
            reached = max(reached, end)
        holes += reached < measure.length
        gaps += holes
        if not holes:
            filled.add(max((0, 1), key=staves[voice].count))
    present: set[int] = {strand.staff for strand in measure.strands} | {
        staff for _, staff, *_ in measure.rests
    }
    return gaps, len(present - filled)


def numbers_of(
    *, measure: MeasureInput, voice_of: Sequence[int], rest_voice: Sequence[int]
) -> list[int]:
    """The number of each voice of a measure, those of rests alone included, as MusicXML numbers
    them; ``voice_of`` is the voice of each strand and ``rest_voice`` that of each rest, -1 for
    none. On the staff holding most of the voice's notes (a voice of rests alone, that of its
    rests), from 1 on the upper staff and from 5 on the lower one, by mean height, the upper
    first, rests alone after the notes; past the room of a staff, after the numbers of both."""
    voices: int = max([*voice_of, *rest_voice], default=-1) + 1
    pitches: list[list[float]] = [[] for _ in range(voices)]
    staves: list[list[int]] = [[] for _ in range(voices)]
    for strand, voice in zip(measure.strands, voice_of, strict=True):
        if voice >= 0:
            pitches[voice].extend(chord.pitch for chord in strand.chords)
            staves[voice].extend([strand.staff] * len(strand.notes))
    for (_, staff, *_), voice in zip(measure.rests, rest_voice, strict=True):
        if voice >= 0 and not pitches[voice]:
            staves[voice].append(staff)
    numbers: list[int] = [0] * voices
    past: int = 2 * VOICES_PER_STAFF
    for staff in (0, 1):
        order: list[int] = sorted(
            (voice for voice in range(voices) if max((0, 1), key=staves[voice].count) == staff),
            key=lambda voice: (
                not pitches[voice],
                -sum(pitches[voice]) / max(1, len(pitches[voice])),
            ),
        )
        for rank, voice in enumerate(order):
            if rank < VOICES_PER_STAFF:
                numbers[voice] = _FIRST_VOICE[staff] + rank
            else:
                past += 1
                numbers[voice] = past
    return numbers


def give_number(*, numbers: list[int], voice: int, number: int) -> None:
    """Give ``voice`` the ``number`` (above 0) of the voice a tie into it starts in, so the tie
    stays in one written voice; the voice that held that number takes the other's."""
    if number > 0 and numbers[voice] != number:
        if number in numbers:
            numbers[numbers.index(number)] = numbers[voice]
        numbers[voice] = number
