import unittest

import numpy as np

from Speed.live_pipeline import LiveEmgPipeline


def config():
    return {
        "source": {
            "service": "Native_LSL",
            "stream": "NVX136_Data",
            "sampling_rate_hz": 500,
            "input_units": "V",
        },
        "hands": {
            "right": {"flexor": 1, "extensor": 2},
            "left": {"flexor": 0, "extensor": 0},
        },
        "stages": {
            "filtering": {
                "enabled": True, "low_hz": 20, "high_hz": 200,
                "notch_hz": 50, "notch_q": 30, "order": 4,
            },
            "tkeo": {"enabled": True},
            "envelope": {
                "enabled": True, "cutoff_hz": 5, "order": 2,
                "rectification": "positive",
            },
            "contraction_detector": {
                "enabled": True, "baseline_seconds": 0.1,
                "onset_sigma": 4, "offset_sigma": 2,
                "min_threshold_v2": 1e-12, "min_on_ms": 25,
                "min_off_ms": 60, "refractory_ms": 100,
            },
        },
    }


class LivePipelineTests(unittest.TestCase):
    def test_all_preview_stages_are_produced_for_both_hands(self):
        pipeline = LiveEmgPipeline(config())
        n = 100
        t = np.arange(n) / 500
        samples = np.column_stack((
            1e-3 * np.sin(2 * np.pi * 80 * t),
            8e-4 * np.sin(2 * np.pi * 90 * t),
            np.zeros(n),
        ))
        timestamps = np.arange(n, dtype=np.int64) * 2_000_000
        result = pipeline.process(samples, timestamps, 500)

        expected = {
            "raw", "common_mode", "filtered", "tkeo",
            "rectified", "envelope", "detector",
            "threshold_high", "threshold_low", "hand_active", "hand_strength",
        }
        self.assertEqual(set(result.right), expected)
        self.assertEqual(result.right["filtered"].shape, (n, 2))
        self.assertEqual(result.right["hand_strength"].shape, (n, 2))
        np.testing.assert_allclose(result.right["hand_strength"][:, 0],
                                   result.right["hand_strength"][:, 1])
        self.assertEqual(result.left["raw"].shape, (n, 2))
        np.testing.assert_allclose(result.right["common_mode"], result.right["raw"])
        np.testing.assert_array_equal(result.left["raw"], np.zeros((n, 2)))

    def test_hand_strength_tracks_running_peak_until_hand_contraction_ends(self):
        from types import SimpleNamespace

        envelope = np.array([[0.1, 0.0], [0.2, 0.0], [0.8, 0.1], [0.3, 0.0], [0.0, 0.0]])
        active_channels = np.array([[False, False], [True, False], [True, False], [True, False], [False, False]])
        hand_active = np.array([False, True, True, True, False])
        detection = SimpleNamespace(channel_active=active_channels, active=hand_active)
        strength, peak = LiveEmgPipeline._update_hand_strength(envelope, detection, 0.0)
        np.testing.assert_allclose(strength, [0.0, 0.2, 0.8, 0.8, 0.0])
        self.assertAlmostEqual(peak, 0.0)

    def test_car_removes_configurable_shared_component_and_preserves_difference(self):
        from Speed.common_mode_stage import PerHandCommonModeStage
        from Speed.pipeline import HandInput, InputFrame

        stage = PerHandCommonModeStage(500, enabled=True, algorithm="car", car_strength=1.0)
        common = np.array([1.0, 2.0, 3.0])
        differential = np.array([0.1, 0.2, 0.3])
        samples = np.column_stack((common + differential, common - differential))
        hand = HandInput(samples_v=samples, enabled=True)
        disabled = HandInput(samples_v=np.zeros((3, 2)), enabled=False)
        frame = InputFrame(timestamps_ns=np.arange(3, dtype=np.int64),
                           right=hand, left=disabled, sampling_rate_hz=500.0)
        result = stage.process(frame)
        np.testing.assert_allclose(result.right.common_mode_cancelled_v[:, 0], differential)
        np.testing.assert_allclose(result.right.common_mode_cancelled_v[:, 1], -differential)

    def test_nlms_common_mode_can_be_enabled_per_hand(self):
        cfg = config()
        cfg["stages"]["common_mode"] = {"enabled": True}
        pipeline = LiveEmgPipeline(cfg)
        n = 100
        t = np.arange(n) / 500
        samples = np.column_stack((
            1e-3 * np.sin(2 * np.pi * 80 * t),
            8e-4 * np.sin(2 * np.pi * 80 * t + 0.1),
        ))
        timestamps = np.arange(n, dtype=np.int64) * 2_000_000
        result = pipeline.process(samples, timestamps, 500)
        self.assertTrue(np.isfinite(result.right["common_mode"]).all())
        self.assertFalse(np.allclose(result.right["common_mode"], result.right["raw"]))

    def test_recalibration_resets_detector_baseline_only(self):
        pipeline = LiveEmgPipeline(config())
        n = 80
        samples = np.zeros((n, 2), dtype=np.float64)
        timestamps = np.arange(n, dtype=np.int64) * 2_000_000
        pipeline.process(samples, timestamps, 500)
        self.assertTrue(pipeline.detector._right.channels[0].ready)

        pipeline.recalibrate()
        self.assertFalse(pipeline.detector._right.channels[0].ready)
        # Filter history is deliberately not reset by detector recalibration.
        self.assertIsNotNone(pipeline.filtering._right._band_zi[0])

    def test_detector_is_safely_disabled_if_tkeo_or_envelope_is_bypassed(self):
        cfg = config()
        cfg["stages"]["tkeo"]["enabled"] = False
        pipeline = LiveEmgPipeline(cfg)
        self.assertFalse(pipeline.detector_dependencies_ok)
        self.assertFalse(pipeline.detector.config.enabled)

    def test_channel_numbers_are_one_based_and_units_are_converted(self):
        cfg = config()
        cfg["source"]["input_units"] = "mV"
        pipeline = LiveEmgPipeline(cfg)
        samples = np.zeros((4, 2), dtype=np.float64)
        samples[:, 0] = 2.0
        samples[:, 1] = -3.0
        timestamps = np.arange(4, dtype=np.int64) * 2_000_000
        result = pipeline.process(samples, timestamps, 500)
        np.testing.assert_allclose(result.right["raw"][:, 0], 0.002)
        np.testing.assert_allclose(result.right["raw"][:, 1], -0.003)

    def test_invalid_channel_pair_is_rejected(self):
        cfg = config()
        cfg["hands"]["right"]["extensor"] = 0
        with self.assertRaises(ValueError):
            LiveEmgPipeline(cfg)


if __name__ == "__main__":
    unittest.main()
