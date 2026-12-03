from __future__ import annotations

import unittest

import numpy as np

from Speed.filtering_stage import FilterConfig, PerHandFilteringStage


def sinusoid_amplitude(signal, time_s, frequency_hz):
    basis = np.column_stack((
        np.sin(2 * np.pi * frequency_hz * time_s),
        np.cos(2 * np.pi * frequency_hz * time_s),
    ))
    return float(np.linalg.norm(np.linalg.lstsq(basis, signal, rcond=None)[0]))


class FilteringStageTests(unittest.TestCase):
    def test_bandpass_preserves_passband_and_attenuates_stopbands(self):
        fs = 500.0
        t = np.arange(5000) / fs
        wanted = np.sin(2 * np.pi * 80 * t)
        signal = wanted + 2 * np.sin(2 * np.pi * 5 * t) + 2 * np.sin(2 * np.pi * 230 * t)
        pair = np.column_stack((signal, signal))
        stage = PerHandFilteringStage(fs, FilterConfig(20, 150, 0, 30, 4))
        result = stage.process(pair).right.filtered_v[:, 0]
        tail_t = t[500:]
        self.assertAlmostEqual(sinusoid_amplitude(result[500:], tail_t, 80), 1.0, delta=0.02)
        self.assertLess(sinusoid_amplitude(result[500:], tail_t, 5), 0.02)
        self.assertLess(sinusoid_amplitude(result[500:], tail_t, 230), 0.02)

    def test_notch_attenuates_mains_frequency(self):
        fs = 500.0
        t = np.arange(5000) / fs
        signal = np.sin(2 * np.pi * 80 * t) + np.sin(2 * np.pi * 50 * t)
        pair = np.column_stack((signal, signal))
        stage = PerHandFilteringStage(fs, FilterConfig(10, 200, 50, 30, 4))
        result = stage.process(pair).right.filtered_v[:, 0]
        mains_amplitude = sinusoid_amplitude(result[1000:], t[1000:], 50)
        wanted_amplitude = sinusoid_amplitude(result[1000:], t[1000:], 80)
        self.assertLess(mains_amplitude, 0.01)
        self.assertAlmostEqual(wanted_amplitude, 1.0, delta=0.02)

    def test_chunked_processing_matches_single_block(self):
        rng = np.random.default_rng(7)
        samples = rng.normal(size=(2000, 2))
        cfg = FilterConfig()
        whole = PerHandFilteringStage(500, cfg).process(samples).right.filtered_v
        chunked_stage = PerHandFilteringStage(500, cfg)
        chunks = [
            chunked_stage.process(samples[:317]).right.filtered_v,
            chunked_stage.process(samples[317:1200]).right.filtered_v,
            chunked_stage.process(samples[1200:]).right.filtered_v,
        ]
        np.testing.assert_allclose(np.vstack(chunks), whole, rtol=1e-11, atol=1e-11)

    def test_right_and_left_states_are_independent(self):
        t = np.arange(1000) / 500
        right = np.column_stack((np.sin(2*np.pi*40*t), np.sin(2*np.pi*60*t)))
        left = np.column_stack((np.sin(2*np.pi*90*t), np.sin(2*np.pi*110*t)))
        both = PerHandFilteringStage(500).process(right, left)
        only_right = PerHandFilteringStage(500).process(right).right.filtered_v
        np.testing.assert_allclose(both.right.filtered_v, only_right, rtol=1e-12, atol=1e-12)

    def test_disabled_filter_is_exact_passthrough(self):
        samples = np.arange(40, dtype=float).reshape(20, 2)
        result = PerHandFilteringStage(500, FilterConfig(enabled=False)).process(samples)
        np.testing.assert_array_equal(result.right.filtered_v, samples)
        self.assertFalse(result.right.filtering_applied)

    def test_rejects_invalid_frequency_and_nonfinite_samples(self):
        with self.assertRaises(ValueError):
            PerHandFilteringStage(500, FilterConfig(low_hz=200, high_hz=100))
        stage = PerHandFilteringStage(500)
        samples = np.zeros((10, 2))
        samples[0, 0] = np.nan
        with self.assertRaises(ValueError):
            stage.process(samples)


if __name__ == "__main__":
    unittest.main()
