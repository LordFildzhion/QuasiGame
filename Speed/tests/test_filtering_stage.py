from __future__ import annotations

import unittest

import numpy as np

from Speed.filtering_stage import FilterConfig, PerHandFilteringStage


class FilteringStageTests(unittest.TestCase):
    def test_bandpass_attenuates_out_of_band_components(self):
        fs = 500.0
        t = np.arange(5000) / fs
        wanted = np.sin(2 * np.pi * 80 * t)
        low_noise = 2 * np.sin(2 * np.pi * 5 * t)
        high_noise = 2 * np.sin(2 * np.pi * 230 * t)
        signal = wanted + low_noise + high_noise
        pair = np.column_stack((signal, signal))
        stage = PerHandFilteringStage(fs, FilterConfig(20, 150, 0, 30, 4))
        result = stage.process(pair).right.filtered_v
        # Ignore startup transient; compare RMS of the wanted-band and filtered output.
        self.assertLess(np.std(result[500:] - wanted[500:]), 0.25)

    def test_notch_attenuates_mains_frequency(self):
        fs = 500.0
        t = np.arange(5000) / fs
        signal = np.sin(2 * np.pi * 80 * t) + np.sin(2 * np.pi * 50 * t)
        pair = np.column_stack((signal, signal))
        stage = PerHandFilteringStage(fs, FilterConfig(10, 200, 50, 30, 4))
        result = stage.process(pair).right.filtered_v[:, 0]
        before = np.std(result[1000:] * np.sin(2 * np.pi * 50 * t[1000:]))
        self.assertLess(before, 0.08)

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
        stage_both = PerHandFilteringStage(500)
        both = stage_both.process(right, left)
        stage_right = PerHandFilteringStage(500)
        only_right = stage_right.process(right).right.filtered_v
        np.testing.assert_allclose(both.right.filtered_v, only_right, rtol=1e-12, atol=1e-12)

    def test_disabled_filter_is_exact_passthrough(self):
        samples = np.arange(40, dtype=float).reshape(20, 2)
        stage = PerHandFilteringStage(500, FilterConfig(enabled=False))
        result = stage.process(samples)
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
