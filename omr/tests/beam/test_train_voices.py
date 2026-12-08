"""How the voice model's weights are learned."""

import unittest

import numpy as np
from numpy.typing import NDArray

from omr.beam.train import _learn
from omr.beam.voice_model import FEATURES


class LearnTests(unittest.TestCase):
    def test_a_weight_stays_a_cost_even_where_the_right_seating_counts_more(self) -> None:
        # two seatings of one measure: the right one counts feature 0 once, the wrong one
        # feature 1 once
        features: NDArray[np.float64] = np.zeros((2, len(FEATURES)))
        features[0, 0] = 1.0
        features[1, 1] = 1.0
        learned: list[float] = _learn(
            decisions=[(features, np.zeros(2), np.array([1.0, 0.0]))], device="cpu"
        )
        self.assertLessEqual(learned[0], 0.0)
        self.assertLess(learned[1], learned[0])
        self.assertTrue(all(weight <= 0.0 for weight in learned))

    def test_a_feature_left_out_keeps_no_weight(self) -> None:
        features: NDArray[np.float64] = np.zeros((2, len(FEATURES)))
        features[1, 1] = 1.0
        learned: list[float] = _learn(
            decisions=[(features, np.zeros(2), np.array([1.0, 0.0]))],
            device="cpu",
            frozen=[1],
        )
        self.assertEqual(learned[1], 0.0)
