from __future__ import annotations

import unittest

import numpy as np

from Speed.filtering_stage import FilteredFrame, HandFilteredSignal
from Speed.tkeo_stage import PerHandTkeoStage, TkeoConfig


class TkeoStageTests(unittest.TestCase):
    @staticmethod
    def frame(right, left=None):
        right = np.asarray(right, dtype=np.float64)
        left_enabled = left is not None
        left_array = np.zeros_like(right) if left is None else np.asarray(left, dtype=np.float64)
        return FilteredFrame(
            right=HandFilteredSignal(right, right.copy(), True, True),
            left=HandFilteredSignal(left_array, left_array.copy(), left_enabled, left_enabled),
        )

    def test_matches_discrete_tkeo_formula_with_one_sample_delay(self):
        signal = np.array([0.0, 1.0, 4.0, 2.0, 0.0])
        pair = np.column_stack((signal, signal * 2))
        output = PerHandTkeoStage().process(self.frame(pair)).right.tkeo_v2
        expected = np.array([0.0, 0.0, 1.0, 14.0, 4.0])
        np.testing.assert_allclose(output[:, 0], expected)
        np.testing.assert_allclose(output[:, 1], expected * 4)

    def test_signed_negative_values_are_preserved(self):
        signal = np.array([1.0, 0.0, 1.0])
        pair = np.column_stack((signal, signal))
        output = PerHandTkeoStage().process(self.frame(pair)).right.tkeo_v2
        self.assertAlmostEqual(output[2, 0], -1.0)

    def test_chunked_processing_matches_single_block(self):
        rng = np.random.default_rng(11)
        samples = rng.normal(size=(1000, 2))
        whole = PerHandTkeoStage().process(self.frame(samples)).right.tkeo_v2
        stage = PerHandTkeoStage()
        parts = [
            stage.process(self.frame(samples[:1])).right.tkeo_v2,
            stage.process(self.frame(samples[1:37])).right.tkeo_v2,
            stage.process(self.frame(samples[37:])).right.tkeo_v2,
        ]
        np.testing.assert_array_equal(np.vstack(parts), whole)

    def test_hands_and_channels_have_independent_state(self):
        right = np.column_stack((np.arange(20.0), np.arange(20.0) ** 2))
        left = right[::-1].copy()
        both = PerHandTkeoStage().process(self.frame(right, left))
        only_right = PerHandTkeoStage().process(self.frame(right)).right.tkeo_v2
        np.testing.assert_array_equal(both.right.tkeo_v2, only_right)
        self.assertFalse(both.left.tkeo_v2 is both.right.tkeo_v2)

    def test_disabled_is_exact_passthrough(self):
        samples = np.arange(40.0).reshape(20, 2)
        result = PerHandTkeoStage(TkeoConfig(enabled=False)).process(self.frame(samples))
        np.testing.assert_array_equal(result.right.tkeo_v2, samples)
        self.assertFalse(result.right.tkeo_applied)

    def test_reset_restarts_startup_delay(self):
        samples = np.ones((5, 2))
        stage = PerHandTkeoStage()
        stage.process(self.frame(samples))
        stage.reset()
        output = stage.process(self.frame(samples)).right.tkeo_v2
        np.testing.assert_array_equal(output[:2], np.zeros((2, 2)))

    def test_rejects_invalid_samples(self):
        samples = np.zeros((5, 2))
        samples[2, 1] = np.inf
        with self.assertRaises(ValueError):
            PerHandTkeoStage().process(self.frame(samples))


if __name__ == "__main__":
    unittest.main()
