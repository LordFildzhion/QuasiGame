from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
MULINES = ROOT / "Resonance" / "mulines"
sys.path.insert(0, str(MULINES))

from contraction_detector import ContractionDetectorSettings, ContractionEventDetector
from noise_quality import AdaptiveMainsCanceller
from emg_interpreter import FilterConfig, StreamingEMGFrontEnd


class TimestampMonotonicityTests(unittest.TestCase):
    def test_mains_canceller_never_turns_duplicate_timestamp_into_zeros(self):
        samples = np.array([
            [1.0, -0.5],
            [0.8, -0.4],
            [0.6, -0.3],
            [0.4, -0.2],
        ])
        timestamps = np.array([0, 2_000_000, 2_000_000, 4_000_000], dtype=np.int64)
        result = AdaptiveMainsCanceller(500.0).process(samples, timestamps)
        np.testing.assert_array_equal(result.samples[2], samples[2])

    def test_duplicate_timestamp_does_not_restart_quiet_calibration(self):
        detector = ContractionEventDetector(
            500.0,
            settings=ContractionDetectorSettings(calibration_seconds=0.004),
        )
        values = np.zeros((3, 2), dtype=float)
        timestamps = np.array([0, 0, 2_000_000], dtype=np.int64)
        detector.process(values, timestamps_ns=timestamps)
        self.assertEqual(detector.ready, (True, True))

    def test_duplicate_timestamp_does_not_drop_or_zero_an_emg_sample(self):
        config = FilterConfig(
            low_hz=20, high_hz=200, notch_hz=None,
            rms_window_ms=20, attack_ms=8, release_ms=25,
            tkeo_enabled=True,
        )
        samples = np.array([
            [0.1, 0.2],
            [0.2, 0.1],
            [0.2, 0.1],  # repeated clock value, but a real sample
            [0.3, 0.4],
        ])
        timestamps = np.array([0, 2_000_000, 2_000_000, 4_000_000], dtype=np.int64)
        actual = StreamingEMGFrontEnd(500.0, config).process(samples, timestamps)
        expected = StreamingEMGFrontEnd(500.0, config).process(samples)
        np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-15)
        self.assertTrue(np.isfinite(actual).all())
        self.assertGreater(float(np.max(actual[2])), 0.0)


if __name__ == "__main__":
    unittest.main()
