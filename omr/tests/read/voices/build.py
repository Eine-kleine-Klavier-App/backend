"""Strands built for the tests of the voices."""

from fractions import Fraction

from omr.read.voices.strands import Chord, Strand


def one_chord(
    *, note: int, start: int, end: int, pitch: float, up: bool | None, staff: int = 0
) -> Strand:
    """A strand of one note on ``staff``."""
    strand: Strand = Strand(staff=staff, up=up)
    strand.chords.append(
        Chord(start=Fraction(start), end=Fraction(end), pitch=pitch, size=1, low=pitch, high=pitch)
    )
    strand.notes.append(note)
    return strand
