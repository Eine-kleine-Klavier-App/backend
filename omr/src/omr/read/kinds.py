"""The kinds of sign the classifier names, and the music-font codes that draw them."""

from enum import StrEnum

from omr.read.layers import Layer


class Kind(StrEnum):
    """What one sign is; the order of the members is the classifier's numbering of them."""

    HEAD_BLACK = "head_black"
    HEAD_HALF = "head_half"
    HEAD_WHOLE = "head_whole"
    FLAT = "flat"
    NATURAL = "natural"
    SHARP = "sharp"
    DOUBLE_SHARP = "double_sharp"
    DOUBLE_FLAT = "double_flat"
    NATURAL_SHARP = "natural_sharp"
    PAREN_LEFT = "paren_left"
    PAREN_RIGHT = "paren_right"
    CLEF_G = "clef_g"
    CLEF_F = "clef_f"
    CLEF_C = "clef_c"
    REST_WHOLE = "rest_whole"
    REST_HALF = "rest_half"
    REST_QUARTER = "rest_quarter"
    REST_8TH = "rest_8th"
    REST_16TH = "rest_16th"
    REST_32ND = "rest_32nd"
    REST_64TH = "rest_64th"
    FLAG_8TH = "flag_8th"
    FLAG_16TH = "flag_16th"
    FLAG_32ND = "flag_32nd"
    FLAG_64TH = "flag_64th"
    DIGIT_0 = "digit_0"
    DIGIT_1 = "digit_1"
    DIGIT_2 = "digit_2"
    DIGIT_3 = "digit_3"
    DIGIT_4 = "digit_4"
    DIGIT_5 = "digit_5"
    DIGIT_6 = "digit_6"
    DIGIT_7 = "digit_7"
    DIGIT_8 = "digit_8"
    DIGIT_9 = "digit_9"
    TIME_COMMON = "time_common"
    TIME_CUT = "time_cut"
    OCTAVE_8 = "octave_8"
    OCTAVE_15 = "octave_15"
    # a small head: a grace note
    HEAD_GRACE = "head_grace"
    STACCATO = "staccato"
    STACCATISSIMO = "staccatissimo"
    TENUTO = "tenuto"
    ACCENT = "accent"
    MARCATO = "marcato"
    FERMATA = "fermata"
    TRILL = "trill"
    # a mordent without the line through it (a short trill) and with it
    MORDENT_UPPER = "mordent_upper"
    MORDENT_LOWER = "mordent_lower"
    TURN = "turn"
    TURN_INVERTED = "turn_inverted"
    TREMOLO_1 = "tremolo_1"
    TREMOLO_2 = "tremolo_2"
    TREMOLO_3 = "tremolo_3"
    # the slash through the stem of a grace note
    GRACE_SLASH = "grace_slash"
    DYNAMIC_PPP = "dynamic_ppp"
    DYNAMIC_PP = "dynamic_pp"
    DYNAMIC_P = "dynamic_p"
    DYNAMIC_MP = "dynamic_mp"
    DYNAMIC_MF = "dynamic_mf"
    DYNAMIC_F = "dynamic_f"
    DYNAMIC_FF = "dynamic_ff"
    DYNAMIC_FFF = "dynamic_fff"
    # a dynamic the app does not hold (sfz, fp ...): named so that it is left out
    DYNAMIC_OTHER = "dynamic_other"
    PEDAL_START = "pedal_start"
    PEDAL_STOP = "pedal_stop"
    # not a sign at all: a speck of paint on something else
    NONE = "none"


DIGITS: tuple[Kind, ...] = (
    Kind.DIGIT_0,
    Kind.DIGIT_1,
    Kind.DIGIT_2,
    Kind.DIGIT_3,
    Kind.DIGIT_4,
    Kind.DIGIT_5,
    Kind.DIGIT_6,
    Kind.DIGIT_7,
    Kind.DIGIT_8,
    Kind.DIGIT_9,
)

_ACCIDENTALS: tuple[Kind, ...] = (
    Kind.FLAT,
    Kind.NATURAL,
    Kind.SHARP,
    Kind.DOUBLE_SHARP,
    Kind.DOUBLE_FLAT,
    Kind.NATURAL_SHARP,
    Kind.PAREN_LEFT,
    Kind.PAREN_RIGHT,
)

# the kinds a sign of each layer may be
LAYER_KINDS: dict[Layer, tuple[Kind, ...]] = {
    Layer.NOTEHEAD: (Kind.HEAD_BLACK, Kind.HEAD_HALF, Kind.HEAD_WHOLE, Kind.HEAD_GRACE),
    Layer.ACCIDENTAL: _ACCIDENTALS,
    Layer.KEY_SIGNATURE: _ACCIDENTALS,
    Layer.CLEF: (Kind.CLEF_G, Kind.CLEF_F, Kind.CLEF_C),
    Layer.REST: (
        Kind.REST_WHOLE,
        Kind.REST_HALF,
        Kind.REST_QUARTER,
        Kind.REST_8TH,
        Kind.REST_16TH,
        Kind.REST_32ND,
        Kind.REST_64TH,
    ),
    Layer.FLAG: (Kind.FLAG_8TH, Kind.FLAG_16TH, Kind.FLAG_32ND, Kind.FLAG_64TH),
    Layer.TIME_SIGNATURE: (*DIGITS, Kind.TIME_COMMON, Kind.TIME_CUT),
    Layer.OCTAVE_LINE: (Kind.OCTAVE_8, Kind.OCTAVE_15),
    # the number of a tuplet; its bracket is no sign
    Layer.TUPLET: DIGITS,
    Layer.ARTICULATION: (
        Kind.STACCATO,
        Kind.STACCATISSIMO,
        Kind.TENUTO,
        Kind.ACCENT,
        Kind.MARCATO,
        Kind.FERMATA,
        Kind.TRILL,
        Kind.MORDENT_UPPER,
        Kind.MORDENT_LOWER,
        Kind.TURN,
        Kind.TURN_INVERTED,
        Kind.TREMOLO_1,
        Kind.TREMOLO_2,
        Kind.TREMOLO_3,
        Kind.GRACE_SLASH,
    ),
    Layer.DYNAMIC: (
        Kind.DYNAMIC_PPP,
        Kind.DYNAMIC_PP,
        Kind.DYNAMIC_P,
        Kind.DYNAMIC_MP,
        Kind.DYNAMIC_MF,
        Kind.DYNAMIC_F,
        Kind.DYNAMIC_FF,
        Kind.DYNAMIC_FFF,
        Kind.DYNAMIC_OTHER,
    ),
    Layer.PEDAL: (Kind.PEDAL_START, Kind.PEDAL_STOP),
    # fingering is written in digits; hairpins, arpeggios and voltas are lines, no sign
    Layer.FINGERING: DIGITS,
}
