import configparser
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from Resonance.live_speed_adapter import _LivePipelineTransform


def pipeline_config():
    return {
        "source": {
            "service": "test",
            "stream": "test_emg",
            "sampling_rate_hz": 500,
            "input_units": "V",
        },
        "hands": {
            "right": {"flexor": 1, "extensor": 2},
            "left": {"flexor": 0, "extensor": 0},
        },
        "stages": {
            "common_mode": {"enabled": False},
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


class ChannelBlock(np.ndarray):
    def __new__(cls, data, timestamps):
        obj = np.asarray(data, dtype=np.float64).view(cls)
        obj.TS = np.asarray(timestamps, dtype=np.int64)
        return obj

    def __array_finalize__(self, obj):
        if obj is None:
            return
        self.TS = getattr(obj, "TS", None)


class LiveSpeedAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config_path = self.root / "pipeline_config.json"
        self.settings_path = self.root / "pipeline_settings.ini"
        self.config_path.write_text(
            json.dumps(pipeline_config()), encoding="utf-8"
        )
        self.write_settings()

    def tearDown(self):
        self.temp.cleanup()

    def write_settings(self, **overrides):
        values = {
            "right_flexor": "1",
            "right_extensor": "2",
            "left_flexor": "0",
            "left_extensor": "0",
            "input_units": "V",
            "filtering_enabled": "true",
            "filter_low_hz": "20",
            "filter_high_hz": "200",
            "notch_hz": "50",
            "notch_q": "30",
            "filter_order": "4",
            "tkeo_enabled": "true",
            "envelope_enabled": "true",
            "envelope_cutoff_hz": "5",
            "envelope_order": "2",
            "rectification": "positive",
            "detector_enabled": "true",
            "baseline_seconds": "0.1",
            "onset_sigma": "4",
            "offset_sigma": "2",
            "min_threshold_v2": "1e-12",
            "min_on_ms": "25",
            "min_off_ms": "60",
            "refractory_ms": "100",
            "recalibrate_counter": "0",
            "output_stage": "envelope",
            "common_mode_enabled": "false",
            "common_mode_filter_length_ms": "120",
            "common_mode_adaptation_rate": "0.015",
            "common_mode_reference_mean_seconds": "0.5",
        }
        values.update({key: str(value) for key, value in overrides.items()})
        parser = configparser.ConfigParser()
        parser["pipeline"] = values
        with self.settings_path.open("w", encoding="utf-8") as file:
            parser.write(file)

    def block(self, start, count=100):
        indices = np.arange(start, start + count)
        time_s = indices / 500.0
        data = np.column_stack((
            1e-3 * np.sin(2 * np.pi * 80 * time_s),
            8e-4 * np.sin(2 * np.pi * 90 * time_s),
            np.zeros(count),
        ))
        timestamps = indices.astype(np.int64) * 2_000_000
        return ChannelBlock(data, timestamps)


    def test_invalid_initial_ui_settings_fall_back_to_json_defaults(self):
        self.settings_path.write_text(
            "[pipeline]\\nfilter_low_hz=not-a-number\\n",
            encoding="utf-8",
        )
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)

        self.assertIsNotNone(runtime.pipeline)
        self.assertEqual(runtime.pipeline.filtering.config.low_hz, 20.0)
        values = runtime.process(self.block(0))
        self.assertEqual(values.shape, (100, 4))

    def test_adapter_returns_one_selected_resonance_output(self):
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)
        values = runtime.process(self.block(0))

        self.assertEqual(values.shape, (100, 4))
        self.assertTrue(np.isfinite(values).all())
        self.assertTrue(np.all(values >= 0.0))
        np.testing.assert_array_equal(values[:, 2:], np.zeros((100, 2)))

    def test_hand_strength_is_a_fixed_four_channel_analog_output(self):
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)
        self.write_settings(output_stage="hand_strength")
        runtime.reload(force=True)
        values = runtime.process(self.block(0))
        self.assertEqual(values.shape, (100, 4))
        self.assertTrue(np.isfinite(values).all())
        np.testing.assert_allclose(values[:, 0], values[:, 1])
        np.testing.assert_array_equal(values[:, 2:], np.zeros((100, 2)))

    def test_common_mode_setting_rebuilds_pipeline_and_enables_nlms(self):
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)
        self.write_settings(common_mode_enabled="true")
        runtime.reload(force=True)
        self.assertTrue(runtime.pipeline.common_mode.enabled)

    def test_changing_output_stage_does_not_rebuild_processing_pipeline(self):
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)
        original_pipeline = runtime.pipeline
        self.write_settings(output_stage="raw")
        runtime.reload(force=True)

        self.assertIs(runtime.pipeline, original_pipeline)
        self.assertEqual(runtime.output_stage, "raw")
        values = runtime.process(self.block(0))
        self.assertEqual(values.shape, (100, 4))
        self.assertTrue(np.any(values[:, 0] < 0.0))

    def test_recalibration_setting_resets_detector_without_rebuilding_pipeline(self):
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)
        runtime.process(self.block(0))
        original_pipeline = runtime.pipeline
        self.assertTrue(original_pipeline.detector._right.channels[0].ready)

        self.write_settings(recalibrate_counter=1)
        runtime.reload(force=True)

        self.assertIs(runtime.pipeline, original_pipeline)
        self.assertFalse(runtime.pipeline.detector._right.channels[0].ready)


    def test_integer_settings_accept_qsettings_numeric_serialization(self):
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)
        self.write_settings(
            right_flexor="1.0",
            right_extensor="2.0",
            filter_order="4.0",
        )
        runtime.reload(force=True)

        self.assertEqual(runtime.pipeline.layout.right.flexor, 1)
        self.assertEqual(runtime.pipeline.layout.right.extensor, 2)
        self.assertEqual(runtime.pipeline.filtering.config.order, 4)

    def test_processing_parameter_change_rebuilds_pipeline(self):
        runtime = _LivePipelineTransform(self.config_path, self.settings_path, 500)
        original_pipeline = runtime.pipeline

        self.write_settings(filter_low_hz=25)
        runtime.reload(force=True)

        self.assertIsNot(runtime.pipeline, original_pipeline)
        self.assertEqual(runtime.pipeline.filtering.config.low_hz, 25.0)


if __name__ == "__main__":
    unittest.main()
