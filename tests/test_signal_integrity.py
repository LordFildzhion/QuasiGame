from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Resonance/mulines"))

from adaptive_normalizer import RollingNormalizerConfig
from contraction_detector import ContractionDetectorSettings, ContractionEventDetector
from emg_interpreter import FilterConfig, StreamingEMGFrontEnd, calibrate_from_recording, load_hdf5_recording
from noise_quality import AdaptiveMainsCanceller, MainsCancellerConfig, SignalQualityConfig, SignalQualityMonitor


class SignalIntegrityTests(unittest.TestCase):
    def test_filter_and_adaptive_configs_reject_nonfinite_parameters(self):
        for factory, field in ((FilterConfig, "attack_ms"), (FilterConfig, "notch_q"),
                               (RollingNormalizerConfig, "window_seconds"),
                               (MainsCancellerConfig, "adaptation_rate"),
                               (SignalQualityConfig, "update_interval_ms")):
            for value in (float("nan"), float("inf")):
                with self.subTest(config=factory.__name__, field=field, value=value):
                    with self.assertRaises(ValueError):
                        factory(**{field: value}).validate(500)
        with self.assertRaises(ValueError):
            FilterConfig().validate(float("inf"))
        with self.assertRaises(ValueError):
            SignalQualityConfig(minimum_finite_fraction=0).validate(500)

    def test_nyquist_limits_are_enforced(self):
        for config in (FilterConfig(high_hz=250), FilterConfig(low_hz=0), FilterConfig(notch_hz=250)):
            with self.subTest(config=config):
                with self.assertRaises(ValueError):
                    config.validate(500)

    def test_causal_filter_is_invariant_to_chunk_boundaries(self):
        rng = np.random.default_rng(412)
        samples = rng.normal(0, 1e-6, (2000, 2))
        timestamps = np.arange(len(samples), dtype=np.int64) * 2_000_000
        whole = StreamingEMGFrontEnd(500).process(samples, timestamps)
        processor = StreamingEMGFrontEnd(500)
        boundaries = [0, 1, 18, 43, 199, 1000, 1001, len(samples)]
        split = np.concatenate([processor.process(samples[a:b], timestamps[a:b])
                                for a, b in zip(boundaries, boundaries[1:])])
        np.testing.assert_allclose(split, whole, rtol=1e-12, atol=1e-18)

    def test_rms_matches_known_sine_amplitude(self):
        fs = 500
        t = np.arange(fs * 5) / fs
        samples = 2e-6 * np.sin(2 * np.pi * 90 * t)
        config = FilterConfig(notch_hz=None, rms_window_ms=100, attack_ms=5, release_ms=5)
        output = StreamingEMGFrontEnd(fs, config).process(np.column_stack((samples, samples)))
        self.assertAlmostEqual(float(np.mean(output[-fs:, 0])) / (2e-6 / np.sqrt(2)), 1, delta=0.02)

    def test_invalid_input_recovers_without_nan_poisoning(self):
        samples = np.random.default_rng(1).normal(0, 1e-6, (1000, 2))
        samples[400, 0] = np.nan
        output = StreamingEMGFrontEnd(500).process(samples)
        self.assertTrue(np.isfinite(output).all())
        self.assertTrue(np.all(output[400] == 0))
        self.assertGreater(float(output[-1, 1]), 0)

    def test_psd_distinguishes_mains_from_in_band_emg(self):
        t = np.arange(1000) / 500
        monitor = SignalQualityMonitor(500)
        self.assertGreater(monitor._mains_fraction(np.sin(2 * np.pi * 50 * t)), 0.99)
        self.assertLess(monitor._mains_fraction(np.sin(2 * np.pi * 90 * t)), 0.01)

    def test_adaptive_canceller_reduces_mains_without_removing_90hz(self):
        fs = 500
        t = np.arange(fs * 10) / fs
        x = 5e-6 * np.sin(2 * np.pi * 50 * t) + 1e-6 * np.sin(2 * np.pi * 90 * t)
        frame = AdaptiveMainsCanceller(fs).process(np.column_stack((x, x)))
        tail = slice(-fs * 2, None)
        def amplitude(values, frequency):
            return 2 * abs(np.mean(values[tail] * np.exp(-2j * np.pi * frequency * t[tail])))
        self.assertLess(amplitude(frame.samples[:, 0], 50) / amplitude(x, 50), 0.1)
        self.assertAlmostEqual(amplitude(frame.samples[:, 0], 90) / amplitude(x, 90), 1, delta=0.05)

    def mvc_fixture(self):
        fs = 500
        t = np.arange(fs * 6) / fs
        samples = np.column_stack((np.sin(2 * np.pi * 90 * t), np.sin(2 * np.pi * 80 * t))) * 1e-6
        samples[(t >= 2) & (t < 3.5), 0] *= 10
        samples[(t >= 4) & (t < 5.5), 1] *= 10
        kwargs = dict(rest_interval=(0, 1.5), left_mvc_interval=(2, 3.5),
                      right_mvc_interval=(4, 5.5), left_channel_index=0, right_channel_index=1)
        return samples, [], fs, np.rint(t * 1e9).astype(np.int64), kwargs

    def test_mvc_calibration_separates_rest_from_load(self):
        samples, labels, fs, times, kwargs = self.mvc_fixture()
        calibration, _ = calibrate_from_recording(samples, labels, fs, times, **kwargs)
        self.assertGreater(calibration.left_mvc_rms, calibration.left_threshold_rms * 5)
        self.assertGreater(calibration.right_mvc_rms, calibration.right_threshold_rms * 5)
        calibration.validate()

    def test_mvc_rejects_negative_channel_and_negative_edge_trim(self):
        samples, labels, fs, times, kwargs = self.mvc_fixture()
        for changes in ({"left_channel_index": -1, "right_channel_index": 0}, {"edge_trim_ms": -1}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    calibrate_from_recording(samples, labels, fs, times, **(kwargs | changes))

    def test_hdf5_block_timestamps_preserve_sample_order(self):
        import h5py
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recording.h5"
            with h5py.File(path, "w") as file:
                group = file.create_group("numeric")
                group.create_dataset("data", data=np.zeros((1000, 2)))
                info = group.create_group("streamInfo")
                info.create_dataset("samplingRate", data=[500.0])
                blocks = np.array([(10_098_000_000 + i * 100_000_000, 50) for i in range(20)],
                                  dtype=[("created", "u8"), ("samples", "u4")])
                group.create_dataset("blocks", data=blocks)
            data, _, rate, times, name = load_hdf5_recording(path)
        self.assertEqual((data.shape, rate, name), ((1000, 2), 500, "numeric"))
        np.testing.assert_array_equal(times, np.arange(1000, dtype=np.int64) * 2_000_000)


class DetectorContinuityTests(unittest.TestCase):
    def detector(self):
        return ContractionEventDetector(500, ContractionDetectorSettings(
            calibration_seconds=0.1, signal_timeout=0.02))

    def test_time_discontinuity_cancels_unfinished_contraction(self):
        values = np.full((80, 2), 1e-6)
        values[50:60] = 2e-6
        for gap in (1_000_000_000, -100_000_000):
            for split in (False, True):
                with self.subTest(gap=gap, split=split):
                    times = np.arange(len(values), dtype=np.int64) * 2_000_000
                    times[60:] += gap
                    detector = self.detector()
                    if split:
                        detector.process(values[:60], timestamps_ns=times[:60])
                        events, _ = detector.process(values[60:], timestamps_ns=times[60:])
                    else:
                        events, _ = detector.process(values, timestamps_ns=times)
                    self.assertEqual(events, [])

    def test_mask_is_not_mutated(self):
        values = np.array([[np.nan, 1e-6], [1e-6, 1e-6]])
        mask = np.ones((2, 2), dtype=bool)
        self.detector().process(values, valid_mask=mask)
        self.assertTrue(mask.all())

    def test_reconnect_recalibrates_and_allows_new_events(self):
        values = np.full((150, 2), 1e-6)
        values[50:60] = 4e-6
        values[110:130] = 2e-6
        times = np.arange(len(values), dtype=np.int64) * 2_000_000
        times[60:] += 1_000_000_000
        events, _ = self.detector().process(values, timestamps_ns=times)
        self.assertEqual([event.arm for event in events], ["left", "right"])
        self.assertTrue(all(event.timestamp_ns > 1_200_000_000 for event in events))
        self.assertEqual([event.strength for event in events], [.5, .5])
        self.assertEqual([event.max_signal_value for event in events], [4e-6, 4e-6])

    def test_contiguous_contraction_is_identical_across_chunks(self):
        values = np.full((100, 2), 1e-6)
        values[50:70] = 2e-6
        times = np.arange(len(values), dtype=np.int64) * 2_000_000
        expected, pulses = self.detector().process(values, timestamps_ns=times)
        detector = self.detector()
        actual, outputs = [], []
        for start in range(0, len(values), 7):
            events, output = detector.process(values[start:start + 7], timestamps_ns=times[start:start + 7])
            actual.extend(events)
            outputs.append(output)
        self.assertEqual(len(expected), 2)
        self.assertEqual([(e.arm, e.strength, e.timestamp_ns) for e in actual],
                         [(e.arm, e.strength, e.timestamp_ns) for e in expected])
        np.testing.assert_array_equal(np.concatenate(outputs), pulses)


if __name__ == "__main__":
    unittest.main()
