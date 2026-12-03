"""The marks of the layers of a page drawn here."""

import numpy as np
from numpy.typing import NDArray

from omr.read.layers import Layer
from omr.read.marks import Mark, find_marks


def test_a_notehead_is_the_box_around_its_centre_and_near_blobs_of_a_clef_are_one_mark() -> None:
    layers: NDArray[np.bool_] = np.zeros((len(Layer), 200, 300), dtype=bool)
    layers[list(Layer).index(Layer.NOTEHEAD), 92:108, 90:110] = True
    clef: int = list(Layer).index(Layer.CLEF)
    layers[clef, 50:60, 50:60] = True
    layers[clef, 63:70, 50:60] = True

    marks: list[Mark] = find_marks(layers=layers, heads=np.array([[100.0, 100.0]]), staves=[])

    assert [(mark.layer, mark.left, mark.top, mark.width, mark.height) for mark in marks] == [
        (Layer.NOTEHEAD, 90, 92, 20, 16),
        (Layer.CLEF, 50, 50, 10, 20),
    ]
