from __future__ import annotations

import unittest

import numpy as np

from Speed.tkeo_stage import HandTkeoSignal, TkeoFrame
from Speed.envelope_stage import EnvelopeConfig, PerHandEnvelopeStage


class EnvelopeStageTests(unittest.TestCase):
    @staticmethod
    def frame(right, left=None):
        right = np.asarray(right, dtype=np.float64)
        left_enabled = left is not None
        left_array = np.zeros_like(right) if left is None else np.asarray(left, dtype=np.float64)
        return TkeoFrame(
            right=HandTkeoSignal(right, right, True, True),
            left=HandTkeoSignal(left_array, left_array, left_enabled, left_enabled),
        )

    def test_positive_rectification_clips_negative_tkeo(self):
        samples = np.column_stack(([-2.0, 3.0, -1.0, 4.0], [1.0, -1.0, 2.0, -2.0]))
        result = PerHandEnvelopeStage(500).process(self.frame(samples)).right
        expected = np.maximum(samples, 0.0)
        np.testing.assert_array_equal(result.rectified_v2, expected)
        self.assertTrue(np.all(result.envelope_v2 >= 0.0))

    def test_lowpass_envelope_smooths_a_step(self):
        samples = np.ones((1000, 2))
        samples[:100] = 0.0
        result = PerHandEnvelopeStage(500).process(self.frame(samples)).right.envelope_v2
        self.assertLess(result[105, 0], 0.1)
        self.assertGreater(result[150, 0], 0.9)
        self.assertGreater(result[-1, 0], 0.98)
        self.assertLess(float(np.max(result[:, 0])), 1.05)

    def test_chunked_processing_matches_single_block(self):
        rng = np.random.default_rng(12)
        samples = np.maximum(rng.normal(size=(1200, 2)), 0.0)
        whole = PerHandEnvelopeStage(500).process(self.frame(samples)).right.envelope_v2
        stage = PerHandEnvelopeStage(500)
        parts = [
            stage.process(self.frame(samples[:113])).right.envelope_v2,
            stage.process(self.frame(samples[113:777])).right.envelope_v2,
            stage.process(self.frame(samples[777:])).right.envelope_v2,
        ]
        np.testing.assert_allclose(np.vstack(parts), whole, rtol=1e-11, atol=1e-12)

    def test_right_and_left_filter_states_are_independent(self):
        right = np.ones((300, 2))
        left = np.full((300, 2), 3.0)
        both = PerHandEnvelopeStage(500).process(self.frame(right, left))
        only_right = PerHandEnvelopeStage(500).process(self.frame(right)).right.envelope_v2
        np.testing.assert_array_equal(both.right.envelope_v2, only_right)
        self.assertGreater(both.left.envelope_v2[-1, 0], both.right.envelope_v2[-1, 0])

    def test_disabled_is_exact_passthrough(self):
        samples = np.array([[-1.0, 2.0], [3.0, -4.0]])
        result = PerHandEnvelopeStage(500, EnvelopeConfig(enabled=False)).process(self.frame(samples)).right
        np.testing.assert_array_equal(result.envelope_v2, samples)
        self.assertFalse(result.envelope_applied)

    def test_absolute_rectification_is_available(self):
        samples = np.array([[-1.0, -2.0], [1.0, 2.0]])
        result = PerHandEnvelopeStage(
            500, EnvelopeConfig(rectification="absolute")
        ).process(self.frame(samples)).right
        np.testing.assert_array_equal(result.rectified_v2, np.abs(samples))

    def test_rejects_invalid_configuration_and_nonfinite_samples(self):
        with self.assertRaises(ValueError):
            PerHandEnvelopeStage(500, EnvelopeConfig(cutoff_hz=250))
        samples = np.zeros((10, 2))
        samples[0, 0] = np.nan
        with self.assertRaises(ValueError):
            PerHandEnvelopeStage(500).process(self.frame(samples))


if __name__ == "__main__":
    unittest.main()
