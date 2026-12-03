"""Find the staves of a page from its picture alone."""

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray

_INK_BELOW: int = 128
_COLUMN_STEP: int = 8
# the share of the page's width that straight thin ink must fill for a row to be a staff line;
# low, since a beam lying on a line hides most of it
_LINE_SHARE: float = 0.015
# the share of a staff's length that each of its lines must be inked for
_UNBROKEN: float = 0.95
# the shortest staff, in its own line spacings
_SHORTEST: int = 8
# the first two lines of a staff stand this many of the page's commonest steps apart
_GAP_FROM: float = 0.7
_GAP_TO: float = 1.3
# each later line stands no farther than this from where it must be: in pixels, or as a share of
# the gap of the first two, whichever is more
_LINE_OFF_PX: float = 1.5
_LINE_OFF_SHARE: float = 0.1


@dataclass(frozen=True, slots=True)
class Staff:
    """Five lines, as the y of each in page pixels from the top one, and where they run."""

    lines: tuple[float, ...]
    left: int
    right: int

    @property
    def spacing(self) -> float:
        return (self.lines[-1] - self.lines[0]) / 4


def spacing_of(*, staves: Sequence[Staff]) -> float:
    """The staff spacing of a page: the median of its staves'."""
    return float(np.median([staff.spacing for staff in staves]))


def find_staves(*, image: NDArray[np.uint8]) -> list[Staff]:
    """The page's staves from top to bottom. The page is taken to be straight, not skewed."""
    ink: NDArray[np.uint8] = (image < _INK_BELOW).astype(np.uint8)
    width: int = image.shape[1]

    # down a column, staff lines are the commonest short run of ink and their distance the
    # commonest step from one run to the next
    thicknesses: list[int] = []
    steps: list[int] = []
    for column in ink[:, ::_COLUMN_STEP].T:
        edges: NDArray[np.int64] = np.flatnonzero(np.diff(column, prepend=0, append=0))
        starts: NDArray[np.int64] = edges[::2]
        thicknesses.extend((edges[1::2] - starts).tolist())
        steps.extend(np.diff(starts).tolist())
    if not steps:
        return []
    thickness: int = int(np.bincount(thicknesses).argmax())
    spacing: int = int(np.bincount(steps).argmax())

    # what is taller than a line, such as a beam or a head, is not part of one
    thick: NDArray[np.uint8] = cv2.morphologyEx(
        ink, cv2.MORPH_OPEN, np.ones((2 * thickness + 1, 1), dtype=np.uint8)
    ).astype(np.uint8)
    # longer than a ledger line
    straight: NDArray[np.uint8] = cv2.morphologyEx(
        ink & (1 - thick), cv2.MORPH_OPEN, np.ones((1, 2 * spacing), dtype=np.uint8)
    ).astype(np.uint8)
    filled: NDArray[np.int64] = straight.sum(axis=1, dtype=np.int64)
    rows: NDArray[np.int64] = np.flatnonzero(filled >= width * _LINE_SHARE)
    if not rows.size:
        return []
    candidates: list[float] = [
        float(np.average(run, weights=filled[run]))
        for run in np.split(rows, np.flatnonzero(np.diff(rows) > 1) + 1)
    ]

    # every five candidates that make a staff, with which candidates each one takes
    possible: list[tuple[Staff, set[int]]] = []
    for first, top in enumerate(candidates):
        for second in range(first + 1, len(candidates)):
            gap: float = candidates[second] - top
            if gap > _GAP_TO * spacing:
                break
            if gap < _GAP_FROM * spacing:
                continue

            # the other lines are looked for where they must be: a slur or a line of an
            # octave sign may lie between them
            members: list[int] = [first, second]
            for number in range(2, 5):
                # from the whole span so far: a spacing of 15.5 px shows as 15 and 16
                expected: float = top + number * (candidates[members[-1]] - top) / (number - 1)
                nearest: int = min(
                    range(len(candidates)), key=lambda index: abs(candidates[index] - expected)
                )
                if abs(candidates[nearest] - expected) > max(_LINE_OFF_PX, _LINE_OFF_SHARE * gap):
                    break
                members.append(nearest)
            if len(members) < 5:
                continue

            lines: tuple[float, ...] = tuple(candidates[index] for index in members)
            # the staff's ends are looked for in all the ink: under a clef or a beam the lines
            # are no longer thin, but they do not stop. The longest stretch where four of the
            # five heights are inked leaves out a brace and stray strokes
            inked: list[NDArray[np.bool_]] = [
                ink[max(0, round(y) - 1) : round(y) + 2].any(axis=0) for y in lines
            ]
            present: NDArray[np.int_] = np.stack(inked).sum(axis=0)
            bounds: NDArray[np.int_] = np.flatnonzero(
                np.diff((present >= 4).astype(np.int8), prepend=0, append=0)
            )
            if not bounds.size:
                continue
            longest: int = int(np.argmax(bounds[1::2] - bounds[::2]))
            left: int = int(bounds[::2][longest])
            right: int = int(bounds[1::2][longest])
            # all five run unbroken from end to end; a long stroke one step above or below does
            # not, except over a short stretch
            if right - left < _SHORTEST * gap or min(line[left:right].mean() for line in inked) < (
                _UNBROKEN
            ):
                continue
            possible.append((Staff(lines=lines, left=left, right=right), set(members)))

    # strokes above a staff can pass for lines of a short one, so the longest staves go first
    staves: list[Staff] = []
    used: set[int] = set()
    for staff, taken in sorted(possible, key=lambda item: item[0].left - item[0].right):
        if not used & taken:
            used |= taken
            staves.append(staff)
    return sorted(staves, key=lambda staff: staff.lines[0])
