from __future__ import annotations

import unittest

import numpy as np

from Speed.pipeline import HandInput, InputFrame
from Speed.common_mode_stage import PerHandCommonModeStage


class PerHandCommonModeStageTests(unittest.TestCase):
    def make_frame(self, right, left=None, fs=500.0):
        right = np.asarray(right, dtype=np.float64)
        left_array = (np.zeros_like(right) if left is None
                      else np.asarray(left, dtype=np.float64))
        return InputFrame(
            timestamps_ns=np.arange(len(right), dtype=np.int64) * int(1e9 / fs),
            right=HandInput(right, True),
            left=HandInput(left_array, left is not None),
            sampling_rate_hz=fs,
        )

    def test_disabled_is_exact_passthrough(self):
        raw = np.arange(40, dtype=np.float64).reshape(20, 2)
        output = PerHandCommonModeStage(500).process(self.make_frame(raw))
        np.testing.assert_array_equal(output.right.raw_v, raw)
        np.testing.assert_array_equal(output.right.common_mode_cancelled_v, raw)
        self.assertFalse(output.right.cancellation_applied)

    def test_each_hand_has_independent_output_and_disabled_hand_stays_disabled(self):
        raw = np.column_stack((np.sin(np.arange(200) / 7), np.cos(np.arange(200) / 9)))
        stage = PerHandCommonModeStage(500, enabled=True)
        output = stage.process(self.make_frame(raw))
        self.assertTrue(output.right.cancellation_applied)
        self.assertFalse(output.left.enabled)
        self.assertFalse(output.left.cancellation_applied)
        self.assertEqual(output.right.common_mode_cancelled_v.shape, (200, 2))
        self.assertEqual(output.left.common_mode_cancelled_v.shape, (200, 2))
        self.assertTrue(np.isfinite(output.right.common_mode_cancelled_v).all())

    def test_setting_change_resets_adaptive_state(self):
        raw = np.column_stack((np.sin(np.arange(100) / 5), np.sin(np.arange(100) / 5)))
        stage = PerHandCommonModeStage(500, enabled=True)
        first = stage.process(self.make_frame(raw)).right.common_mode_cancelled_v
        stage.set_enabled(False)
        passthrough = stage.process(self.make_frame(raw)).right.common_mode_cancelled_v
        np.testing.assert_array_equal(passthrough, raw)
        stage.set_enabled(True)
        after_reset = stage.process(self.make_frame(raw)).right.common_mode_cancelled_v
        np.testing.assert_allclose(after_reset, first, rtol=0, atol=1e-12)

    def test_rejects_sampling_rate_mismatch(self):
        raw = np.zeros((10, 2))
        with self.assertRaises(ValueError):
            PerHandCommonModeStage(500).process(self.make_frame(raw, fs=1000))


if __name__ == "__main__":
    unittest.main()
