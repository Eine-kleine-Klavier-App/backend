"""What stands on a page, as the rules see it: named signs, and the patches of paint of the layers
whose shape matters. The networks and the labels give it in the same form."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import cv2
import numpy as np
from numpy.typing import NDArray

from omr.read.kinds import Kind
from omr.read.layers import Layer
from omr.read.staves import Staff

if TYPE_CHECKING:
    # for the annotation only: the rules must not need torch
    from omr.read.recognized import RecognizedPage


# the layers whose named marks are signs of the page; noteheads are kept apart
SIGN_LAYERS: tuple[Layer, ...] = (
    Layer.CLEF,
    Layer.KEY_SIGNATURE,
    Layer.TIME_SIGNATURE,
    Layer.ACCIDENTAL,
    Layer.FLAG,
    Layer.REST,
    Layer.OCTAVE_LINE,
    Layer.TUPLET,
    Layer.ARTICULATION,
    Layer.DYNAMIC,
    Layer.PEDAL,
    Layer.FINGERING,
)
# a name other than the likeliest is taken only with at least this chance, and only where the
# likeliest one contradicts the notation itself; chosen on pages of an unfamiliar font, where it
# mends most wrong heads and spoils none
TAKEN_FROM: float = 0.03


@dataclass(frozen=True, slots=True)
class PlacedSign:
    """A named sign; its box is (left, top, right, bottom) on the page. ``kind`` is the likeliest
    name; ``names`` holds all the names offered with their chances, and is empty for a sign that
    can only be what it is called."""

    layer: Layer
    kind: Kind
    box: tuple[float, float, float, float]
    names: tuple[tuple[Kind, float], ...] = ()

    def chance_of(self, kind: Kind) -> float:
        """The chance the sign was offered as ``kind`` with."""
        return next((chance for name, chance in self.names if name is kind), 0.0)


@dataclass(frozen=True, slots=True)
class Blob:
    """A connected patch of paint: where its box starts and which pixels of the box are its."""

    left: int
    top: int
    mask: NDArray[np.bool_]


@dataclass(frozen=True, slots=True)
class PageSymbols:
    """``shape`` is (height, width) of the page the places are on; ``verticals`` are stems and
    barlines together, since only what they hold tells them apart; ``curves`` are ties and
    slurs, ``octave_strokes`` the paint of octave lines; ``hairpins``, ``arpeggios`` and
    ``voltas`` the paint of those lines, which have no name."""

    shape: tuple[int, int]
    staves: Sequence[Staff]
    heads: Sequence[PlacedSign]
    signs: Sequence[PlacedSign]
    verticals: Sequence[Blob]
    beams: Sequence[Blob]
    ledgers: Sequence[Blob]
    dots: Sequence[Blob]
    curves: Sequence[Blob] = ()
    octave_strokes: Sequence[Blob] = ()
    hairpins: Sequence[Blob] = ()
    arpeggios: Sequence[Blob] = ()
    voltas: Sequence[Blob] = ()


def blobs_of(*, paint: NDArray[np.bool_]) -> list[Blob]:
    labels: NDArray[np.int32]
    count, components, stats, _ = cv2.connectedComponentsWithStats(paint.astype(np.uint8))
    labels = components.astype(np.int32)
    blobs: list[Blob] = []
    for blob in range(1, count):
        left, top, width, height = stats[blob, :4].tolist()
        blobs.append(
            Blob(left=left, top=top, mask=labels[top : top + height, left : left + width] == blob),
        )
    return blobs


def paint_of(*, blobs: Sequence[Blob], shape: tuple[int, int]) -> NDArray[np.bool_]:
    paint: NDArray[np.bool_] = np.zeros(shape, dtype=bool)
    for blob in blobs:
        height: int
        width: int
        height, width = blob.mask.shape
        paint[blob.top : blob.top + height, blob.left : blob.left + width] |= blob.mask
    return paint


def painted_symbols(
    *,
    planes: NDArray[np.bool_],
    staves: Sequence[Staff],
    heads: Sequence[PlacedSign],
    signs: Sequence[PlacedSign],
) -> PageSymbols:
    """The symbols of a page from its named signs and the paint of each ``Layer`` in ``planes``,
    whose blobs are the strokes no name is given to."""
    layers: list[Layer] = list(Layer)
    return PageSymbols(
        shape=(planes.shape[1], planes.shape[2]),
        staves=staves,
        heads=heads,
        signs=signs,
        verticals=blobs_of(
            paint=planes[layers.index(Layer.STEM)] | planes[layers.index(Layer.BARLINE)]
        ),
        beams=blobs_of(paint=planes[layers.index(Layer.BEAM)]),
        ledgers=blobs_of(paint=planes[layers.index(Layer.LEDGER_LINE)]),
        dots=blobs_of(paint=planes[layers.index(Layer.DOT)]),
        curves=blobs_of(paint=planes[layers.index(Layer.TIE_SLUR)]),
        octave_strokes=blobs_of(paint=planes[layers.index(Layer.OCTAVE_LINE)]),
        hairpins=blobs_of(paint=planes[layers.index(Layer.HAIRPIN)]),
        arpeggios=blobs_of(paint=planes[layers.index(Layer.ARPEGGIO)]),
        voltas=blobs_of(paint=planes[layers.index(Layer.VOLTA)]),
    )


def symbols_of(*, recognized: RecognizedPage) -> PageSymbols:
    """The symbols of a page the networks recognized; a mark named "not a sign" is left out."""
    heads: list[PlacedSign] = []
    signs: list[PlacedSign] = []
    for mark, names in zip(recognized.marks, recognized.names, strict=True):
        kind: Kind = names[0][0]
        if kind is Kind.NONE or mark.layer not in (Layer.NOTEHEAD, *SIGN_LAYERS):
            continue
        sign: PlacedSign = PlacedSign(
            layer=mark.layer,
            kind=kind,
            box=(mark.left, mark.top, mark.left + mark.width, mark.top + mark.height),
            names=names,
        )
        (heads if mark.layer is Layer.NOTEHEAD else signs).append(sign)

    return painted_symbols(
        planes=recognized.planes, staves=recognized.image.staves, heads=heads, signs=signs
    )
