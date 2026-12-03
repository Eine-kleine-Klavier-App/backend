"""The layers the pixel network paints; each holds the kinds of sign that look alike to it
(``LAYER_KINDS``)."""

from enum import StrEnum


class Layer(StrEnum):
    """A layer of the pixel labels; a pixel may belong to several of them."""

    NOTEHEAD = "notehead"
    STEM = "stem"
    BEAM = "beam"
    STAFF_LINE = "staff_line"
    LEDGER_LINE = "ledger_line"
    BARLINE = "barline"
    ACCIDENTAL = "accidental"
    KEY_SIGNATURE = "key_signature"
    CLEF = "clef"
    TIME_SIGNATURE = "time_signature"
    REST = "rest"
    DOT = "dot"
    FLAG = "flag"
    TIE_SLUR = "tie_slur"
    TUPLET = "tuplet"
    OCTAVE_LINE = "octave_line"
    # the marks over a note: staccato apart from the dots of length, ornaments, fermatas
    ARTICULATION = "articulation"
    DYNAMIC = "dynamic"
    HAIRPIN = "hairpin"
    PEDAL = "pedal"
    ARPEGGIO = "arpeggio"
    VOLTA = "volta"
    FINGERING = "fingering"
    OTHER = "other"


# the planes the pixel network gives: one per layer, in the order of Layer, and one more for the
# notehead centres
OUTPUTS: int = len(Layer) + 1
