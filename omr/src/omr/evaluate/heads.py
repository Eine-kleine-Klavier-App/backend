"""The labelled noteheads of a page against the notes read on it: where each true head stands at
the network's scale, and which read notes lie on it."""

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from omr.dataset.labels.formats import AnnotatedPage, NoteLabel

# how far a read notehead may lie from the true one, in pixels of the network's page
HEAD_TOLERANCE: float = 6.0


@dataclass(frozen=True, slots=True)
class LabelledHead:
    """A true notehead: its box in the labels' pixels, its centre at the network's scale, and the
    notes of the score it draws (grace notes left out)."""

    box: list[int]
    centre: NDArray[np.float64]
    notes: list[NoteLabel]


def labelled_heads(
    *, page_data: AnnotatedPage, scale: tuple[float, float]
) -> Mapping[int, LabelledHead]:
    """The heads of the page that draw a note other than a grace note, by symbol id, in the order
    of their first such note."""
    boxes: dict[int, list[int]] = {
        symbol["id"]: symbol["bbox"]
        for symbol in page_data["symbols"]
        if symbol["class"] == "notehead"
    }
    heads: dict[int, LabelledHead] = {}
    for label in page_data["notes"]:
        head_id: int | None = label["head_id"]
        if head_id is None or label["duration"] == "0":
            continue
        if head_id not in heads:
            box: list[int] = boxes[head_id]
            heads[head_id] = LabelledHead(
                box=box,
                centre=np.array(
                    ((box[0] + box[2]) / 2 * scale[0], (box[1] + box[3]) / 2 * scale[1])
                ),
                notes=[],
            )
        heads[head_id].notes.append(label)
    return heads


def read_near(*, spots: NDArray[np.float64], centre: NDArray[np.float64]) -> list[int]:
    """The numbers of the read notes, at ``spots``, that lie on a head at ``centre``."""
    near: list[int] = np.flatnonzero(
        np.linalg.norm(spots - centre, axis=1) <= HEAD_TOLERANCE
    ).tolist()
    return near
