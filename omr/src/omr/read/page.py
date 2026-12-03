"""A page picture brought to the scale the networks read."""

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray

from omr.read.staves import Staff, find_staves, spacing_of

# the pixel network halves the page four times, so its sides must divide by this
SIDE_DIVISOR: int = 16
# the resolution of the pages the networks learned from
DPI: int = 300
# pixels from one staff line to the next on the page the network sees
PAGE_SPACING: int = 16
# staves finer than this, in pixels, are not music, and scaling them up would take the memory
_MIN_SPACING: float = 6
# the longest side a page may take once scaled for the networks, in pixels
_MAX_SCALED: float = 8000


@dataclass(frozen=True, slots=True)
class PageImage:
    """A page at the network's scale: ``ink`` (0 paper, 255 black) with its sides padded to
    ``SIDE_DIVISOR``, its staves, and ``scale``, the (x, y) pixels here to a pixel of the
    picture it was made from."""

    ink: NDArray[np.uint8]
    staves: Sequence[Staff]
    scale: tuple[float, float]


def resample(*, plane: NDArray[np.uint8], size: tuple[int, int]) -> NDArray[np.uint8]:
    """A plane of the page averaged to ``size``, (width, height)."""
    return cv2.resize(plane, size, interpolation=cv2.INTER_AREA).astype(np.uint8)


def prepare_page(*, grey: NDArray[np.uint8]) -> PageImage:
    """The picture of a page, scaled so that its staff spacing is ``PAGE_SPACING``. Raises
    ``ValueError`` when the page has no staves or staves too small to read."""
    staves: list[Staff] = find_staves(image=grey)
    if not staves:
        raise ValueError("No staves were found on the page.")
    spacing: float = spacing_of(staves=staves)
    if spacing < _MIN_SPACING or max(grey.shape) * PAGE_SPACING / spacing > _MAX_SCALED:
        raise ValueError("Its staves are too small.")
    height: int
    width: int
    height, width = grey.shape
    scale: float = PAGE_SPACING / spacing
    out_width: int = round(width * scale)
    out_height: int = round(height * scale)
    sides: tuple[int, int] = (
        -(-out_height // SIDE_DIVISOR) * SIDE_DIVISOR,
        -(-out_width // SIDE_DIVISOR) * SIDE_DIVISOR,
    )
    ink: NDArray[np.uint8] = np.zeros(sides, dtype=np.uint8)
    ink[:out_height, :out_width] = resample(plane=255 - grey, size=(out_width, out_height))
    return PageImage(
        ink=ink,
        staves=find_staves(image=255 - ink),
        scale=(out_width / width, out_height / height),
    )
