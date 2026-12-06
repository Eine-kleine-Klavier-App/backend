"""The music-font characters of an exported PDF page, for the training answers only."""

from dataclasses import dataclass

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pypdfium2.raw as pdfium_raw  # type: ignore[import-untyped]

from omr.read.kinds import DIGITS, Kind

# SMuFL code points as MuseScore writes them into a PDF; noteheads are told by the score instead
GLYPH_KINDS: dict[int, Kind] = {
    0xE260: Kind.FLAT,
    0xE261: Kind.NATURAL,
    0xE262: Kind.SHARP,
    0xE263: Kind.DOUBLE_SHARP,
    0xE264: Kind.DOUBLE_FLAT,
    0xE268: Kind.NATURAL_SHARP,
    0xE26A: Kind.PAREN_LEFT,
    0xE26B: Kind.PAREN_RIGHT,
    **dict.fromkeys(range(0xE050, 0xE055), Kind.CLEF_G),
    0xE05C: Kind.CLEF_C,
    0xE05D: Kind.CLEF_C,
    **dict.fromkeys(range(0xE062, 0xE067), Kind.CLEF_F),
    0xE4E3: Kind.REST_WHOLE,
    0xE4F4: Kind.REST_WHOLE,
    0xE4E4: Kind.REST_HALF,
    0xE4F5: Kind.REST_HALF,
    0xE4E5: Kind.REST_QUARTER,
    0xE4E6: Kind.REST_8TH,
    0xE4E7: Kind.REST_16TH,
    0xE4E8: Kind.REST_32ND,
    0xE4E9: Kind.REST_64TH,
    # up and down flags: the direction is told by the stem
    0xE240: Kind.FLAG_8TH,
    0xE241: Kind.FLAG_8TH,
    0xE242: Kind.FLAG_16TH,
    0xE243: Kind.FLAG_16TH,
    0xE244: Kind.FLAG_32ND,
    0xE245: Kind.FLAG_32ND,
    0xE246: Kind.FLAG_64TH,
    0xE247: Kind.FLAG_64TH,
    **dict(zip(range(0xE080, 0xE08A), DIGITS, strict=True)),
    0xE08A: Kind.TIME_COMMON,
    0xE08B: Kind.TIME_CUT,
    **dict.fromkeys(range(0xE510, 0xE514), Kind.OCTAVE_8),
    **dict.fromkeys(range(0xE514, 0xE517), Kind.OCTAVE_15),
    # marks above and below the note
    0xE4A0: Kind.ACCENT,
    0xE4A1: Kind.ACCENT,
    0xE4A2: Kind.STACCATO,
    0xE4A3: Kind.STACCATO,
    0xE4A4: Kind.TENUTO,
    0xE4A5: Kind.TENUTO,
    0xE4A6: Kind.STACCATISSIMO,
    0xE4A7: Kind.STACCATISSIMO,
    0xE4AC: Kind.MARCATO,
    0xE4AD: Kind.MARCATO,
    0xE4C0: Kind.FERMATA,
    0xE4C1: Kind.FERMATA,
    0xE566: Kind.TRILL,
    0xE567: Kind.TURN,
    0xE568: Kind.TURN_INVERTED,
    0xE56C: Kind.MORDENT_UPPER,
    0xE56D: Kind.MORDENT_LOWER,
    0xE220: Kind.TREMOLO_1,
    0xE221: Kind.TREMOLO_2,
    0xE222: Kind.TREMOLO_3,
    0xE52A: Kind.DYNAMIC_PPP,
    0xE52B: Kind.DYNAMIC_PP,
    0xE520: Kind.DYNAMIC_P,
    0xE52C: Kind.DYNAMIC_MP,
    0xE52D: Kind.DYNAMIC_MF,
    0xE522: Kind.DYNAMIC_F,
    0xE52F: Kind.DYNAMIC_FF,
    0xE530: Kind.DYNAMIC_FFF,
    # the letters alone and the markings beyond ppp to fff, sforzandi, fp
    **dict.fromkeys(
        (0xE521, 0xE523, 0xE524, 0xE525, 0xE526, *range(0xE527, 0xE52A), 0xE52E),
        Kind.DYNAMIC_OTHER,
    ),
    **dict.fromkeys(range(0xE531, 0xE53D), Kind.DYNAMIC_OTHER),
    0xE650: Kind.PEDAL_START,
    0xE655: Kind.PEDAL_STOP,
}


# music fonts keep their signs in Unicode's private use area
_PRIVATE_USE: range = range(0xE000, 0xF900)


@dataclass(frozen=True, slots=True)
class Glyph:
    """One character: its code and the centre of its box, in pixels of the page image."""

    code: int
    x: float
    y: float


def read_glyphs(*, pdf_page: pdfium.PdfPage, x_scale: float, y_scale: float) -> list[Glyph]:
    """The signs written on the page; the scales are image pixels per PDF point."""
    height: float = pdf_page.get_height()
    text_page: pdfium.PdfTextPage = pdf_page.get_textpage()
    glyphs: list[Glyph] = []
    for index in range(text_page.count_chars()):
        code: int = pdfium_raw.FPDFText_GetUnicode(text_page.raw, index)
        if code not in _PRIVATE_USE:
            continue
        left: float
        bottom: float
        right: float
        top: float
        left, bottom, right, top = text_page.get_charbox(index)
        # a PDF counts upwards from the foot of the page
        glyphs.append(
            Glyph(
                code=code,
                x=(left + right) / 2 * x_scale,
                y=(height - (bottom + top) / 2) * y_scale,
            )
        )
    text_page.close()
    return glyphs
