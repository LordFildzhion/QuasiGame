from __future__ import annotations

import unittest

import numpy as np

from Speed.envelope_stage import EnvelopeFrame, HandEnvelopeSignal
from Speed.contraction_detector_stage import DetectorConfig, PerHandContractionDetector


class ContractionDetectorTests(unittest.TestCase):
    @staticmethod
    def frame(right, left=None):
        right = np.asarray(right, dtype=np.float64)
        left_enabled = left is not None
        left_values = np.zeros_like(right) if left is None else np.asarray(left, dtype=np.float64)
        return EnvelopeFrame(
            right=HandEnvelopeSignal(right, right, right, True, True),
            left=HandEnvelopeSignal(left_values, left_values, left_values, left_enabled, left_enabled),
        )

    def test_calibration_then_detects_one_hand_event(self):
        fs = 500
        baseline = np.zeros((500, 2))
        contraction = np.zeros((100, 2))
        contraction[:, 0] = 5e-9
        detector = PerHandContractionDetector(fs)
        result = detector.process(self.frame(np.vstack((baseline, contraction))))
        self.assertTrue(result.right.ready)
        self.assertEqual(len(result.right.events), 1)
        event = result.right.events[0]
        self.assertEqual(event.hand, "right")
        self.assertEqual(event.onset_sample, 500)
        self.assertEqual(event.active_channels, ("flexor",))
        self.assertTrue(result.right.active[-1])

    def test_rejects_short_spike_using_minimum_on_duration(self):
        fs = 500
        baseline = np.zeros((500, 2))
        pulse = np.zeros((8, 2))
        pulse[:, 0] = 1e-8
        tail = np.zeros((100, 2))
        detector = PerHandContractionDetector(fs)
        result = detector.process(self.frame(np.vstack((baseline, pulse, tail))))
        self.assertEqual(result.right.events, ())
        self.assertFalse(np.any(result.right.onset))

    def test_hysteresis_requires_sustained_release(self):
        fs = 500
        baseline = np.zeros((500, 2))
        contraction = np.zeros((100, 2))
        contraction[:, 0] = 5e-9
        release = np.zeros((40, 2))
        detector = PerHandContractionDetector(fs)
        result = detector.process(self.frame(np.vstack((baseline, contraction, release))))
        self.assertEqual(len(result.right.events), 1)
        self.assertTrue(np.any(result.right.offset))
        self.assertFalse(result.right.active[-1])

    def test_two_muscles_form_one_hand_event(self):
        baseline = np.zeros((500, 2))
        flexor = np.zeros((100, 2))
        flexor[:, 0] = 5e-9
        extensor_later = np.zeros((100, 2))
        extensor_later[:, 1] = 6e-9
        tail = np.zeros((50, 2))
        signal = np.vstack((baseline, flexor, extensor_later, tail))
        detector = PerHandContractionDetector(500)
        result = detector.process(self.frame(signal))
        self.assertEqual(len(result.right.events), 1)
        self.assertTrue(np.all(result.right.active[512:650]))
        self.assertTrue(np.any(result.right.channel_active[:, 0]))
        self.assertTrue(np.any(result.right.channel_active[:, 1]))

    def test_baseline_is_adaptive_and_robust_to_outlier(self):
        rng = np.random.default_rng(42)
        baseline = 1e-10 + rng.normal(0, 1e-11, size=(500, 2))
        baseline[100, 0] = 5e-10
        signal = np.vstack((baseline, np.full((50, 2), 8e-10)))
        detector = PerHandContractionDetector(500)
        result = detector.process(self.frame(signal))
        self.assertEqual(len(result.right.events), 1)
        self.assertGreater(result.right.threshold_high_v2[-1, 0], 1e-10)

    def test_block_processing_preserves_detector_state_and_sample_indices(self):
        baseline = np.zeros((500, 2))
        contraction = np.zeros((80, 2))
        contraction[:, 1] = 4e-9
        signal = np.vstack((baseline, contraction))
        whole_detector = PerHandContractionDetector(500)
        whole = whole_detector.process(self.frame(signal))

        chunk_detector = PerHandContractionDetector(500)
        first = chunk_detector.process(self.frame(signal[:233]))
        second = chunk_detector.process(self.frame(signal[233:507]))
        third = chunk_detector.process(self.frame(signal[507:]))
        events = first.right.events + second.right.events + third.right.events
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].onset_sample, whole.right.events[0].onset_sample)
        np.testing.assert_array_equal(
            np.concatenate((first.right.active, second.right.active, third.right.active)),
            whole.right.active,
        )

    def test_disabled_left_hand_stays_disabled(self):
        baseline = np.zeros((500, 2))
        detector = PerHandContractionDetector(500)
        result = detector.process(self.frame(baseline))
        self.assertFalse(result.left.enabled)
        self.assertEqual(result.left.events, ())

    def test_disabled_detector_is_safe_and_emits_no_events(self):
        signal = np.ones((600, 2)) * 1e-8
        detector = PerHandContractionDetector(500, DetectorConfig(enabled=False))
        result = detector.process(self.frame(signal))
        self.assertEqual(result.right.events, ())
        self.assertFalse(np.any(result.right.active))

    def test_validates_config_and_input(self):
        with self.assertRaises(ValueError):
            PerHandContractionDetector(500, DetectorConfig(offset_sigma=5))
        detector = PerHandContractionDetector(500)
        signal = np.zeros((10, 2))
        signal[0, 0] = np.nan
        with self.assertRaises(ValueError):
            detector.process(self.frame(signal))


if __name__ == "__main__":
    unittest.main()
