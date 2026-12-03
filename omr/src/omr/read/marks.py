"""Whole signs out of the planes of a page, whether the network painted them or the labels did."""

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import maximum_filter  # type: ignore[import-untyped]

from omr.read.kinds import LAYER_KINDS
from omr.read.layers import Layer
from omr.read.staves import Staff, spacing_of

_HEAD_THRESHOLD: float = 0.5
_PEAK_WINDOW: int = 5
# peaks closer than this belong to one notehead, and only the strongest of them counts
_HEADS_APART: float = 6.0
# a notehead's box on the network's page, where staff lines are 16 pixels apart
_HEAD_WIDTH: int = 20
_HEAD_HEIGHT: int = 16
# how far apart the blobs of one sign may lie, as the dots of a bass clef do; layers not listed
# keep their blobs apart, because their neighbouring signs stand closer than a sign tears
_JOINED_WITHIN: dict[Layer, int] = {
    Layer.CLEF: 5,
    Layer.REST: 5,
    Layer.FLAG: 5,
    # the letters of "mf" and the dot of "Ped." are blobs of their own
    Layer.DYNAMIC: 5,
    Layer.PEDAL: 5,
}
_SMALLEST: int = 4
# in staff spacings: two digits over each other fill the staff, any one sign of a time
# signature is lower than this
_TWO_DIGITS: float = 3.6
# in staff spacings: the digits of "12" touch too. A part is two of them side by side when it is
# no taller than a digit of a common font, wide enough for two and thin where they touch, which
# one wide digit is not
_ONE_DIGIT_HIGH: float = 2.5
_SIDE_BY_SIDE: float = 2.0
_THIN_JOINT: float = 0.375
# the share of the width, from the left, where the two may touch
_JOINT: tuple[float, float] = (0.3, 0.7)


@dataclass(frozen=True, slots=True)
class Mark:
    """One sign: its layer, its box on the network's page and which pixels of the box are its."""

    layer: Layer
    left: int
    top: int
    width: int
    height: int
    mask: NDArray[np.bool_]


def find_heads(*, head_map: NDArray[np.float32]) -> NDArray[np.float64]:
    """The notehead centres, (x, y) each, in the plane of chances that one is there."""
    peaks: NDArray[np.bool_] = (head_map > _HEAD_THRESHOLD) & (
        head_map == maximum_filter(head_map, size=_PEAK_WINDOW, mode="constant", cval=-np.inf)
    )
    spots: NDArray[np.int_] = np.argwhere(peaks)
    strengths: NDArray[np.float32] = head_map[spots[:, 0], spots[:, 1]]
    kept: list[NDArray[np.float64]] = []
    for spot in spots[np.argsort(-strengths)]:
        centre: NDArray[np.float64] = spot[::-1] + 0.5
        if all(np.linalg.norm(centre - other) >= _HEADS_APART for other in kept):
            kept.append(centre)
    return np.array(kept, dtype=np.float64).reshape(-1, 2)


def find_marks(
    *, layers: NDArray[np.bool_], heads: NDArray[np.float64], staves: Sequence[Staff]
) -> list[Mark]:
    """The marks of every layer whose kinds are told apart.

    ``layers`` has a plane per ``Layer``; ``heads`` and ``staves`` are of the same page. A notehead
    is the box around a centre, since heads often touch; every other mark is a blob.
    """
    marks: list[Mark] = []
    for index, layer in enumerate(Layer):
        if layer not in LAYER_KINDS:
            continue
        if layer is Layer.NOTEHEAD:
            for x, y in heads:
                left: int = max(0, round(float(x) - _HEAD_WIDTH / 2))
                top: int = max(0, round(float(y) - _HEAD_HEIGHT / 2))
                mask: NDArray[np.bool_] = layers[
                    index, top : top + _HEAD_HEIGHT, left : left + _HEAD_WIDTH
                ].copy()
                if mask.size:
                    marks.append(
                        Mark(
                            layer=layer,
                            left=left,
                            top=top,
                            width=mask.shape[1],
                            height=mask.shape[0],
                            mask=mask,
                        )
                    )
            continue

        plane: NDArray[np.uint8] = layers[index].astype(np.uint8)
        reach: int = _JOINED_WITHIN.get(layer, 0)
        grown: NDArray[np.uint8] = (
            cv2.dilate(plane, np.ones((reach + 1, reach + 1), dtype=np.uint8)).astype(np.uint8)
            if reach
            else plane
        )
        count, labels, stats, _ = cv2.connectedComponentsWithStats(grown)
        for blob in range(1, count):
            x0: int
            y0: int
            w: int
            h: int
            x0, y0, w, h = stats[blob, :4].tolist()
            own: NDArray[np.bool_] = (labels[y0 : y0 + h, x0 : x0 + w] == blob) & (
                plane[y0 : y0 + h, x0 : x0 + w] > 0
            )
            parts: list[tuple[int, int, NDArray[np.bool_]]] = [(x0, y0, own)]
            if layer is Layer.TIME_SIGNATURE and staves:
                # the two digits of a signature touch: part them at the staff's middle line
                for staff in staves:
                    middle: int = round(staff.lines[2]) - y0
                    tall: bool = h >= _TWO_DIGITS * staff.spacing
                    if tall and staff.left <= x0 + w / 2 <= staff.right and 0 < middle < h:
                        parts = [(x0, y0, own[:middle]), (x0, y0 + middle, own[middle:])]
                        break

                spacing: float = spacing_of(staves=staves)
                digits: list[tuple[int, int, NDArray[np.bool_]]] = []
                for part_left, part_top, part in parts:
                    inked_rows: NDArray[np.int_] = np.flatnonzero(part.any(axis=1))
                    inked_columns: NDArray[np.int_] = np.flatnonzero(part.any(axis=0))
                    if inked_columns.size:
                        first: int = int(inked_columns[0])
                        width: int = int(inked_columns[-1]) + 1 - first
                        height: int = int(inked_rows[-1] - inked_rows[0]) + 1
                        start: int = first + int(width * _JOINT[0])
                        stop: int = first + int(np.ceil(width * _JOINT[1]))
                        ink: NDArray[np.int_] = part[:, start:stop].sum(axis=0)
                        if (
                            height <= round(_ONE_DIGIT_HIGH * spacing)
                            and width >= round(_SIDE_BY_SIDE * spacing)
                            and ink.min() <= round(_THIN_JOINT * spacing)
                        ):
                            # of the thinnest columns, the one nearest to the middle
                            thinnest: NDArray[np.int_] = start + np.flatnonzero(ink == ink.min())
                            from_middle: NDArray[np.float64] = np.abs(
                                thinnest + 0.5 - first - width / 2
                            )
                            joint: int = int(thinnest[from_middle.argmin()])
                            digits.append((part_left, part_top, part[:, :joint]))
                            digits.append((part_left + joint, part_top, part[:, joint:]))
                            continue
                    digits.append((part_left, part_top, part))
                parts = digits
            for part_left, part_top, part in parts:
                if part.sum() < _SMALLEST:
                    continue
                rows: NDArray[np.int_] = np.flatnonzero(part.any(axis=1))
                columns: NDArray[np.int_] = np.flatnonzero(part.any(axis=0))
                trimmed: NDArray[np.bool_] = part[
                    rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1
                ].copy()
                marks.append(
                    Mark(
                        layer=layer,
                        left=part_left + int(columns[0]),
                        top=part_top + int(rows[0]),
                        width=trimmed.shape[1],
                        height=trimmed.shape[0],
                        mask=trimmed,
                    )
                )
    return marks
