import sys
from pathlib import Path
import unittest

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from contraction_detector import ContractionDetectorSettings, ContractionEventDetector


class DetectorTests(unittest.TestCase):
    @staticmethod
    def values(left, right=None):
        left = np.asarray(left, dtype=float)
        return np.column_stack((left, left if right is None else right))

    def calibrated(self, enabled=(True, True)):
        detector = ContractionEventDetector(10, enabled=enabled)
        events, pulses = detector.process(np.ones((50, 2)))
        self.assertEqual(events, [])
        self.assertFalse(pulses.any())
        return detector

    def test_five_seconds_calibration_uses_maximum_including_last_sample(self):
        detector = ContractionEventDetector(10)
        detector.process(np.ones((49, 2)))
        self.assertEqual(detector.ready, (False, False))
        self.assertEqual(detector.max_noise, (None, None))
        events, pulses = detector.process(self.values([7]))
        self.assertEqual(detector.ready, (True, True))
        self.assertEqual(detector.max_noise, (7, 7))
        self.assertEqual(detector.max_signal_values, (0, 0))
        self.assertEqual(events, [])
        self.assertFalse(pulses.any())
        events, _ = detector.process(self.values([7, 6, 7, 0] * 10))
        self.assertEqual(events, [])
        events, _ = detector.process(self.values([8, 7, 7, 7]))
        self.assertEqual(len(events), 2)
        self.assertTrue(all(e.max_noise == 7 and e.peak_rms == 8 for e in events))

    def test_sustained_signal_emits_only_after_full_quiet_timeout(self):
        detector = self.calibrated()
        events, pulses = detector.process(self.values([4] * 20 + [1, 1]))
        self.assertEqual(events, [])
        self.assertFalse(pulses.any())
        events, pulses = detector.process(self.values([1]))
        self.assertEqual([e.arm for e in events], ["left", "right"])
        np.testing.assert_array_equal(pulses, [[1, 1]])
        events, pulses = detector.process(np.ones((100, 2)))
        self.assertEqual(events, [])
        self.assertFalse(pulses.any())

    def test_above_noise_restarts_timeout_and_preserves_peak_across_blocks(self):
        detector = self.calibrated()
        events, _ = detector.process(self.values([8, 1, 1, 4, 1, 1]))
        self.assertEqual(events, [])
        events, pulses = detector.process(self.values([1]))
        self.assertTrue(all(e.peak_rms == 8 for e in events))
        np.testing.assert_array_equal(pulses, [[1, 1]])

    def test_session_maximum_normalizes_weaker_signals_and_updates_on_records(self):
        detector = self.calibrated()
        events, pulses = detector.process(self.values([8, 1, 1, 1, 4, 1, 1, 1,
                                                       12, 1, 1, 1, 6, 1, 1, 1]))
        left = [e for e in events if e.arm == "left"]
        self.assertEqual([e.strength for e in left], [1, .5, 1, .5])
        self.assertEqual([e.max_signal_value for e in left], [8, 8, 12, 12])
        self.assertEqual([e.sample_index for e in left], [3, 7, 11, 15])
        np.testing.assert_array_equal(pulses[[3, 7, 11, 15], 0], [1, .5, 1, .5])
        self.assertEqual(np.count_nonzero(pulses), 8)
        detector.process(np.ones((1000, 2)))
        events, _ = detector.process(self.values([3, 1, 1, 1]))
        self.assertTrue(all(e.strength == .25 for e in events))
        self.assertEqual(detector.max_noise, (1, 1))

    def test_each_arm_has_its_own_noise_peak_and_session_maximum(self):
        detector = ContractionEventDetector(10)
        detector.process(self.values([1] * 50, [10] * 50))
        events, _ = detector.process(self.values([4, 1, 1, 1, 2, 1, 1, 1],
                                                [20, 10, 10, 10, 12, 10, 10, 10]))
        self.assertEqual([(e.arm, e.strength) for e in events],
                         [("left", 1), ("right", 1), ("left", .5), ("right", .6)])
        self.assertEqual(detector.max_noise, (1, 10))

    def test_single_sample_above_noise_is_a_signal_in_simple_scheme(self):
        detector = self.calibrated()
        events, pulses = detector.process(self.values([2, 1, 1, 1]))
        self.assertEqual(len(events), 2)
        self.assertEqual(np.count_nonzero(pulses), 2)

    def test_zero_noise_and_empty_blocks_do_not_divide_by_zero(self):
        detector = ContractionEventDetector(10)
        detector.process(np.zeros((50, 2)))
        events, pulses = detector.process(np.empty((0, 2)))
        self.assertEqual(events, [])
        self.assertEqual(pulses.shape, (0, 2))
        events, pulses = detector.process(self.values([2, 0, 0, 0]))
        self.assertTrue(all(e.strength == 1 for e in events))
        self.assertTrue(np.isfinite(pulses).all())

    def test_disabled_channel_never_calibrates_or_emits(self):
        detector = self.calibrated(enabled=(False, True))
        events, pulses = detector.process(self.values([8, 1, 1, 1]))
        self.assertEqual([e.arm for e in events], ["right"])
        self.assertFalse(pulses[:, 0].any())
        self.assertEqual(detector.max_noise, (None, 1))

    def test_invalid_data_cancels_pending_signal_without_completing_it(self):
        for value in (np.nan, np.inf, -1):
            with self.subTest(value=value):
                detector = self.calibrated()
                events, pulses = detector.process(self.values([8, value, 1, 1, 1, 1]))
                self.assertEqual(events, [])
                self.assertFalse(pulses.any())
                events, _ = detector.process(self.values([4, 1, 1, 1]))
                self.assertTrue(all(e.strength == .5 for e in events))

    def test_invalid_calibration_restarts_contiguous_quiet_window(self):
        detector = ContractionEventDetector(10)
        detector.process(self.values([9] * 49 + [np.nan] + [1] * 49))
        self.assertEqual(detector.ready, (False, False))
        detector.process(self.values([1]))
        self.assertEqual(detector.max_noise, (1, 1))

    def test_timeout_uses_elapsed_timestamps_instead_of_block_or_sample_count(self):
        detector = self.calibrated()
        times = np.array([5_000_000_000, 5_070_000_000, 5_140_000_000,
                          5_210_000_000, 5_300_000_000], dtype=np.int64)
        events, pulses = detector.process(self.values([4, 1, 1, 1, 1]), timestamps_ns=times)
        self.assertEqual([e.timestamp_ns for e in events], [times[-1], times[-1]])
        self.assertFalse(pulses[:-1].any())

    def test_reset_starts_new_session(self):
        detector = self.calibrated()
        detector.process(self.values([8, 1, 1, 1]))
        detector.reset()
        self.assertEqual(detector.ready, (False, False))
        self.assertEqual(detector.max_signal_values, (0, 0))

    def test_settings_reject_nonpositive_or_nonfinite_durations(self):
        for field in ("calibration_seconds", "signal_timeout"):
            for value in (0, -1, np.nan, np.inf):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        ContractionEventDetector(500, ContractionDetectorSettings(**{field: value}))


if __name__ == '__main__':
    unittest.main()
