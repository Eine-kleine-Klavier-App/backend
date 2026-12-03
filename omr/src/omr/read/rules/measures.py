"""The measures of a page: which staves make a system and where its barlines stand."""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

import cv2
import numpy as np
from numpy.typing import NDArray

from omr.read.rules.links import Links
from omr.read.staves import Staff, spacing_of
from omr.read.symbols import paint_of

# a barline fills almost every row from the top line of the upper staff to the bottom line of the
# lower one; a little less than all of them, since paint tears
_FILLED: float = 0.9
# in staff spacings: how far above and below a system its notes and rests may stand
_CONTENT_MARGIN: float = 4.0


@dataclass(frozen=True, slots=True)
class System:
    """The two staves read together."""

    upper: Staff
    lower: Staff


@dataclass(frozen=True, slots=True)
class Measure:
    """A measure of a system, from the line at its left to the one at its right (or to the end of
    the staves), as x."""

    system: System
    left: float
    right: float


def find_measures(*, links: Links) -> list[Measure]:
    """The measures in reading order.

    Barlines are looked for among the lines no head holds. A stretch between barlines, or after
    the last one, is a measure when it holds a head or a rest: the gap of a double barline, a clef
    before a repeat sign and a courtesy sign hold neither. A staff that no line joins to the next
    is in no system.
    """
    staves: Sequence[Staff] = links.staves
    if not staves:
        return []
    spacing: float = spacing_of(staves=staves)
    others: NDArray[np.bool_] = paint_of(blobs=links.lines, shape=links.shape)
    content: NDArray[np.float64] = np.array(
        [(head.x, head.y) for head in links.heads] + [(rest.x, rest.y) for rest in links.rests],
        dtype=np.float64,
    ).reshape(-1, 2)

    measures: list[Measure] = []
    index: int = 0
    while index + 1 < len(staves):
        system: System = System(upper=staves[index], lower=staves[index + 1])
        top: int = round(system.upper.lines[0])
        bottom: int = round(system.lower.lines[-1]) + 1
        left: int = max(0, min(system.upper.left, system.lower.left) - round(spacing))
        right: int = max(system.upper.right, system.lower.right) + round(spacing)
        # a slightly slanted or ragged line still counts: look a pixel to each side
        wide: NDArray[np.uint8] = cv2.dilate(
            others[top:bottom, left:right].astype(np.uint8), np.ones((1, 3), dtype=np.uint8)
        ).astype(np.uint8)
        columns: NDArray[np.int_] = np.flatnonzero(wide.mean(axis=0) >= _FILLED) + left
        if not columns.size:
            index += 1
            continue

        bounds: list[float] = [
            float(run[0] + run[-1]) / 2
            for run in np.split(columns, np.flatnonzero(np.diff(columns) > 1) + 1)
        ]
        # a measure broken over two systems has no barline at the end of the first
        end: float = float(max(system.upper.right, system.lower.right))
        if end > bounds[-1]:
            bounds.append(end)

        highest: int = max(0, top - round(_CONTENT_MARGIN * spacing))
        lowest: int = bottom + round(_CONTENT_MARGIN * spacing)
        near: NDArray[np.float64] = content[
            (content[:, 1] >= highest) & (content[:, 1] < lowest), 0
        ]
        for before, after in pairwise(bounds):
            if ((near > before) & (near < after)).any():
                measures.append(Measure(system=system, left=before, right=after))
        index += 2
    return measures
