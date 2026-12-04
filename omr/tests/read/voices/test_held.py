"""What a voice holds as it goes through the piece."""

from fractions import Fraction

from omr.read.voices.held import VoiceEnd, end_of
from omr.read.voices.strands import Chord, Strand


def _strand(*, staff: int, up: bool | None, pitches: list[float], first: int = 0) -> Strand:
    """A strand of quarter-note chords of one note, starting at beat ``first``."""
    strand: Strand = Strand(staff=staff, up=up)
    for number, pitch in enumerate(pitches):
        start: Fraction = Fraction(first + number)
        strand.chords.append(
            Chord(start=start, end=start + 1, pitch=pitch, size=1, low=pitch, high=pitch)
        )
        strand.notes.append(number)
    return strand


def test_a_voice_holds_the_last_chord_of_its_strand() -> None:
    strand: Strand = Strand(staff=1, up=True, notes=[0, 1, 2])
    strand.chords.append(
        Chord(start=Fraction(0), end=Fraction(1), pitch=60, size=1, low=60, high=60)
    )
    strand.chords.append(
        Chord(start=Fraction(1), end=Fraction(3), pitch=64, size=2, low=62, high=66)
    )

    end: VoiceEnd = end_of(strand=strand, before=None)

    assert (end.pitch, end.length, end.size, end.low, end.high) == (
        64.0,
        Fraction(2),
        2,
        62.0,
        66.0,
    )
    assert (end.up, end.staff, end.silent_from) == (True, 1, Fraction(3))
    assert (end.notes, end.steps, end.leaps) == (3, 1, 4.0)
    assert end.recent == ((Fraction(0), 60.0), (Fraction(1), 64.0))
    assert end.goes == 0


def test_a_voice_goes_on_from_what_it_held() -> None:
    before: VoiceEnd = end_of(strand=_strand(staff=0, up=True, pitches=[60, 62]), before=None)

    # on the other staff, its stem turned, after a measure of silence
    end: VoiceEnd = end_of(
        strand=_strand(staff=1, up=False, pitches=[55]), before=before, returned=True
    )

    assert (end.notes, end.steps, end.leaps) == (3, 2, 9.0)
    assert (end.goes, end.changes, end.stemmed, end.turns, end.returns) == (1, 1, 1, 1, 1)
    assert end.recent[-1] == (Fraction(0), 55)


def test_a_voice_without_a_stem_counts_no_turn() -> None:
    before: VoiceEnd = end_of(strand=_strand(staff=0, up=None, pitches=[60]), before=None)

    end: VoiceEnd = end_of(strand=_strand(staff=0, up=True, pitches=[62]), before=before)

    assert (end.goes, end.changes, end.stemmed, end.turns, end.returns) == (1, 0, 0, 0, 0)


def test_a_voice_keeps_only_its_recent_chords() -> None:
    end: VoiceEnd = end_of(strand=_strand(staff=0, up=True, pitches=[60.0] * 100), before=None)

    assert len(end.recent) < 100
    assert end.recent[-1] == (Fraction(99), 60.0)
