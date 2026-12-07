"""A distorted crop keeps its labels on its ink."""

import random

import numpy as np
from numpy.typing import NDArray

from omr.train.pages import distort


def test_labels_move_with_the_ink() -> None:
    ink: NDArray[np.uint8] = np.zeros((128, 128), dtype=np.uint8)
    ink[20:50, 90:120] = 255
    targets: NDArray[np.uint8] = np.stack([ink, ink])
    known: NDArray[np.bool_] = np.ones((128, 128), dtype=bool)
    for seed in range(20):
        drawn, planes, inside = distort(
            ink=ink, targets=targets, known=known, rng=random.Random(seed)
        )
        assert (drawn.shape, planes.shape, inside.shape) == ((128, 128), (2, 128, 128), (128, 128))
        painted: NDArray[np.bool_] = drawn >= 128
        labelled: NDArray[np.bool_] = planes[0] >= 128
        assert (painted & labelled).sum() / (painted | labelled).sum() > 0.85
        assert set(np.unique(planes[0]).tolist()) <= {0, 255}
        # only a rim of the crop comes from outside it
        assert inside[8:-8, 8:-8].all()
