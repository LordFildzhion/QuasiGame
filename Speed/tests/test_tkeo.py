from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
MULINES = ROOT / "Resonance" / "mulines"
sys.path.insert(0, str(MULINES))

from tkeo import StreamingTKEO
from emg_interpreter import FilterConfig, StreamingEMGFrontEnd


class StreamingTKEOTests(unittest.TestCase):
    def test_chunk_boundaries_do_not_change_result(self):
        rng = np.random.default_rng(2026)
        samples = rng.normal(size=(1200, 2))
        whole = StreamingTKEO(2).process(samples)
        chunked_operator = StreamingTKEO(2)
        chunked = np.concatenate([
            chunked_operator.process(samples[start:start + 37])
            for start in range(0, len(samples), 37)
        ])
        np.testing.assert_allclose(chunked, whole, rtol=0, atol=0)

    def test_energy_is_nonnegative_and_first_two_samples_are_warmup(self):
        time = np.arange(500) / 500.0
        signal = np.column_stack((
            np.sin(2 * np.pi * 80 * time),
            np.sin(2 * np.pi * 120 * time),
        ))
        result = StreamingTKEO(2).process(signal)
        self.assertTrue(np.all(result >= 0))
        np.testing.assert_array_equal(result[:2], np.zeros((2, 2)))
        self.assertGreater(float(np.mean(result[10:])), 0.0)

    def test_frontend_can_enable_tkeo(self):
        time = np.arange(2000) / 500.0
        samples = np.column_stack((
            1e-6 * np.sin(2 * np.pi * 80 * time),
            1e-6 * np.sin(2 * np.pi * 100 * time),
        ))
        config = FilterConfig(
            low_hz=20, high_hz=200, notch_hz=None,
            rms_window_ms=20, attack_ms=8, release_ms=25,
            tkeo_enabled=True,
        )
        output = StreamingEMGFrontEnd(500, config).process(samples)
        self.assertEqual(output.shape, samples.shape)
        self.assertTrue(np.isfinite(output).all())
        self.assertTrue(np.all(output >= 0))

    def test_reset_clears_operator_history(self):
        operator = StreamingTKEO(2)
        samples = np.ones((8, 2))
        operator.process(samples)
        operator.reset()
        result = operator.process(samples[:2])
        np.testing.assert_array_equal(result, np.zeros((2, 2)))


if __name__ == "__main__":
    unittest.main()
