from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
MULINES = ROOT / "Resonance" / "mulines"
sys.path.insert(0, str(MULINES))

from configured_speed import ConfiguredSpeedProcessor, new_interpreter, read_settings
from contraction_detector import ContractionDetectorSettings
from noise_quality import MainsCancellerConfig


class ConfiguredSpeedSettingsTests(unittest.TestCase):
    def setUp(self):
        self.settings = self.read_custom_json(self.json_config())

    def read_custom_json(self, config, encoding="utf-8"):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps(config, ensure_ascii=False), encoding=encoding)
            return read_settings(path)

    def json_config(self):
        config = json.loads((ROOT / "Resonance/params/speed_configurator.json").read_text(encoding="utf-8-sig"))
        config["filter"].pop("method")
        config["channels"].pop("secondary_channel")
        return config

    def test_json_preserves_strings_booleans_and_utf8_bom(self):
        config = self.json_config()
        config["channels"]["right_sensor_name"] = "Правая рука"
        config["bridge"]["enabled"] = False
        settings = self.read_custom_json(config, encoding="utf-8-sig")
        self.assertEqual(settings.right_sensor_name, "Правая рука")
        self.assertFalse(settings.bridge_enabled)
        self.assertEqual(settings.bridge_port, 8765)

    def test_json_optional_fields_use_existing_defaults(self):
        config = self.json_config()
        config.pop("event_detection")
        config["bridge"].pop("host")
        config["bridge"].pop("port")
        settings = self.read_custom_json(config)
        self.assertEqual(settings.event_detector, ContractionDetectorSettings())
        self.assertEqual((settings.bridge_host, settings.bridge_port), ("127.0.0.1", 8765))

    def test_json_rejects_wrong_value_types(self):
        cases = (("bridge", "enabled", "false"), ("bridge", "port", True),
                 ("bridge", "port", 8765.5), ("channels", "right_channel", 2.5),
                 ("filter", "order", True), ("filter", "low_hz", True),
                 ("source", "sampling_rate_hz", "500"), ("source", "sampling_rate_hz", 10 ** 500),
                 ("source", "stream", 123), ("event_detection", "signal_timeout", None))
        for section, key, value in cases:
            with self.subTest(section=section, key=key, value=value):
                config = self.json_config()
                config[section][key] = value
                with self.assertRaises(ValueError):
                    self.read_custom_json(config)

    def test_json_requires_objects_and_required_fields(self):
        missing_section = self.json_config()
        missing_section.pop("source")
        missing_field = self.json_config()
        missing_field["source"].pop("stream")
        wrong_shape = self.json_config()
        wrong_shape["event_detection"] = []
        for config in ([], None, missing_section, missing_field, wrong_shape):
            with self.subTest(config=config):
                with self.assertRaises(ValueError):
                    self.read_custom_json(config)

    def test_json_rejects_duplicate_keys_and_nonstandard_constants(self):
        invalid = ('{"source": {}, "source": {}}', '{"source": NaN}',
                   '{"source": Infinity}', '{"source": -Infinity}')
        with TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            for contents in invalid:
                with self.subTest(contents=contents):
                    path.write_text(contents, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        read_settings(path)

    def test_json_reader_rejects_ini_content(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text("[source]\nsampling_rate_hz = 500\n", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                read_settings(path)

    def baseline_settings(self, report):
        filters = report["config"]["filter"]
        return replace(
            self.settings,
            threshold_mode="baseline",
            sampling_rate_hz=report["sampling_rate_hz"],
            input_units="V",
            left_channel=report["channels"]["left"]["channel_index"] + 1,
            right_channel=report["channels"]["right"]["channel_index"] + 1,
            low_hz=filters["low_hz"], high_hz=filters["high_hz"],
            notch_hz=filters["notch_hz"], notch_q=filters["notch_q"],
            filter_order=filters["order"], rms_window_ms=filters["rms_window_ms"],
            attack_ms=filters["attack_ms"], release_ms=filters["release_ms"],
        )

    def test_current_profile_uses_separate_bridge_and_event_mode(self):
        settings = read_settings(ROOT / "Resonance" / "params" / "speed_configurator.json")
        self.assertTrue(settings.bridge_enabled)
        self.assertEqual(settings.bridge_host, "127.0.0.1")
        self.assertEqual(settings.bridge_port, 8765)
        self.assertEqual(settings.left_channel, 0)
        self.assertEqual(settings.right_channel, 2)
        self.assertEqual(settings.filter_method, "tkeo")
        self.assertEqual(settings.sensor_channels, (2, 1))
        self.assertEqual(settings.event_detector.calibration_seconds, 5.0)
        self.assertEqual(settings.event_detector.signal_timeout, 0.3)

    def test_legacy_game_section_and_disabled_channel(self):
        config = self.json_config()
        config.pop("bridge")
        config["game"] = {"udp_enabled": True, "udp_host": "127.0.0.1", "udp_port": 8765}
        config["channels"]["left_channel"] = 0
        config["channels"]["right_channel"] = 80
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.json"
            with path.open("w", encoding="utf-8") as file:
                json.dump(config, file)
            settings = read_settings(path)
        self.assertEqual((settings.left_channel, settings.right_channel), (0, 80))
        self.assertEqual(settings.source_indices, (None, 79))
        self.assertTrue(settings.bridge_enabled)

    def test_manual_works_with_missing_or_invalid_baseline_report(self):
        settings = replace(self.settings, threshold_mode="manual")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "baseline.json"
            for contents in (None, "invalid JSON", '{"config": {"mains_canceller": {"adaptation_rate": -1}}}'):
                with self.subTest(contents=contents):
                    if contents is not None:
                        path.write_text(contents, encoding="utf-8")
                    processor = new_interpreter(settings, path)
                    self.assertEqual(processor.mains_config, MainsCancellerConfig())
                    self.assertEqual(processor.adaptive.thresholds.tolist(), [0.0, 0.0])

    def test_full_manual_pipeline_emits_one_event_per_contraction(self):
        settings = replace(
            self.settings, threshold_mode="manual", bridge_enabled=False,
            sampling_rate_hz=500, input_units="V", left_channel=1, right_channel=2,
            low_hz=20, high_hz=200, notch_hz=50, notch_q=30, filter_order=4,
            rms_window_ms=20, attack_ms=8, release_ms=25,
            event_detector=ContractionDetectorSettings(),
        )
        rate = settings.sampling_rate_hz
        count = int(rate * 10)
        times = np.arange(count) / rate
        samples = np.random.default_rng(73).normal(0, 0.15e-6, (count, 2))
        for channel, start in ((settings.left_channel, 6.0), (settings.right_channel, 8.0)):
            envelope = 0.6e-6 + 3e-6 * ((times >= start) & (times < start + 0.35))
            samples[:, channel - 1] += envelope * np.sin(2 * np.pi * 90 * times)
        timestamps = np.rint(times * 1e9).astype(np.int64)

        class Publisher:
            def __init__(self):
                self.events = []

            def publish_events(self, events):
                self.events.extend(events)

        publisher = Publisher()
        with TemporaryDirectory() as directory:
            processor = ConfiguredSpeedProcessor(settings, Path(directory) / "missing.json")
            processor.prepare(rate, samples.shape[1])
            processor.publisher = publisher
            pulses = np.concatenate([
                processor.process(samples[start:start + 50], timestamps[start:start + 50])
                for start in range(0, count, 50)
            ])
        self.assertEqual([event.arm for event in publisher.events], ["left", "right"])
        self.assertTrue(all(0 <= event.strength <= 1 for event in publisher.events))
        self.assertTrue(all(event.timestamp_ns >= 6_000_000_000 for event in publisher.events))
        self.assertEqual(pulses.shape, (count, 2))
        self.assertTrue(np.isfinite(pulses).all())
        self.assertTrue(np.all((pulses >= 0) & (pulses <= 1)))
        expected = np.zeros((count, 2))
        for event in publisher.events:
            row = np.searchsorted(timestamps, event.timestamp_ns)
            expected[row, ("left", "right").index(event.arm)] = event.strength
        np.testing.assert_array_equal(pulses, expected)
        self.assertEqual(np.count_nonzero(pulses), 2)

    def test_baseline_preserves_calibrated_thresholds_and_mains_settings(self):
        report = json.loads((ROOT / "Resonance" / "calib" / "emg_baseline.json").read_text(encoding="utf-8"))
        report["config"]["mains_canceller"]["adaptation_rate"] = 0.03
        settings = self.baseline_settings(report)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "baseline.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            processor = new_interpreter(settings, path)
        self.assertEqual(processor.mains_config.adaptation_rate, 0.03)
        self.assertEqual(processor.adaptive.indices, (0, 1))
        self.assertEqual(processor.adaptive.filter_config.rms_window_ms, settings.rms_window_ms)
        self.assertEqual(processor.adaptive.thresholds.tolist(), [
            report["channels"][side]["activation_threshold_rms"] for side in ("left", "right")
        ])

    def test_nan_source_does_not_complete_a_false_contraction(self):
        settings = replace(
            self.settings, threshold_mode="manual", bridge_enabled=False,
            left_channel=1, right_channel=2, event_detector=ContractionDetectorSettings(),
        )
        times = np.arange(3500) / settings.sampling_rate_hz
        envelope = .6e-6 + 3e-6 * ((times >= 6) & (times < 6.3))
        samples = np.random.default_rng(73).normal(0, .15e-6, (len(times), 2))
        samples += (envelope * np.sin(2 * np.pi * 90 * times))[:, None]
        samples[times >= 6.3] = np.nan
        emitted = []

        class Publisher:
            def publish_events(self, events):
                emitted.extend(events)

        with TemporaryDirectory() as directory:
            processor = ConfiguredSpeedProcessor(settings, Path(directory) / "missing.json")
            processor.prepare(settings.sampling_rate_hz, 2)
            processor.publisher = Publisher()
            for start in range(0, len(times), 50):
                processor.process(samples[start:start + 50], np.rint(times[start:start + 50] * 1e9).astype(np.int64))
        self.assertEqual(emitted, [])

    def test_volts_millivolts_and_microvolts_are_equivalent(self):
        times = np.arange(4000) / 500
        volts = np.random.default_rng(73).normal(0, .15e-6, (len(times), 2))
        envelope = .6e-6 + 3e-6 * ((times >= 6) & (times < 6.35))
        volts += (envelope * np.sin(2 * np.pi * 90 * times))[:, None]
        outputs = []
        with TemporaryDirectory() as directory:
            for unit, volts_per_unit in (("V", 1.0), ("mV", 1e-3), ("uV", 1e-6)):
                settings = replace(self.settings, input_units=unit, left_channel=1, right_channel=2,
                                   bridge_enabled=False, event_detector=ContractionDetectorSettings())
                processor = ConfiguredSpeedProcessor(settings, Path(directory) / "missing.json")
                processor.prepare(500, 2)
                outputs.append(processor.process(volts / volts_per_unit, np.rint(times * 1e9).astype(np.int64)))
        self.assertEqual(np.count_nonzero(outputs[0]), 2)
        for output in outputs[1:]:
            np.testing.assert_allclose(output, outputs[0], rtol=1e-11, atol=1e-13)

    def test_baseline_requires_report_and_matching_channels(self):
        with TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                new_interpreter(replace(self.settings, threshold_mode="baseline"), Path(directory) / "missing.json")
        path = ROOT / "Resonance" / "calib" / "emg_baseline.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        settings = replace(self.baseline_settings(report), left_channel=1)
        with self.assertRaisesRegex(ValueError, "only supports original channels"):
            new_interpreter(settings, path)

    def test_bootstrap_does_not_require_baseline_file(self):
        path = ROOT / "Resonance" / "python" / "Lib" / "site-packages" / "emg_runtime_bootstrap.py"
        spec = importlib.util.spec_from_file_location("speed_bootstrap_under_test", path)
        bootstrap = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bootstrap)
        with TemporaryDirectory() as directory:
            root = Path(directory) / "Resonance"
            for relative in (
                "Resonance/mulines/configured_speed.py", "Resonance/mulines/contraction_detector.py",
                "Resonance/params/speed_configurator.json", "Bridge/config.py", "Bridge/emg_game_bridge.py",
            ):
                required = Path(directory) / relative
                required.parent.mkdir(parents=True, exist_ok=True)
                required.touch()
            bootstrap.__file__ = str(root / "python" / "Lib" / "site-packages" / "emg_runtime_bootstrap.py")
            self.assertEqual(bootstrap.root_directory(), root)

    def bootstrap_profile_fixture(self, directory, include_json):
        path = ROOT / "Resonance/python/Lib/site-packages/emg_runtime_bootstrap.py"
        spec = importlib.util.spec_from_file_location("speed_bootstrap_profile_under_test", path)
        bootstrap = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bootstrap)
        root = Path(directory) / "Resonance"
        for relative in ("mulines/configured_speed.py", "mulines/contraction_detector.py",
                         "../Bridge/config.py", "../Bridge/emg_game_bridge.py"):
            component = root / relative
            component.parent.mkdir(parents=True, exist_ok=True)
            component.touch()
        settings_path = root / "params/speed_configurator.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.with_suffix(".txt").write_text("invalid obsolete configuration", encoding="utf-8")
        if include_json:
            settings_path.write_bytes((ROOT / "Resonance/params/speed_configurator.json").read_bytes())
        bootstrap.__file__ = str(root / "python/Lib/site-packages/emg_runtime_bootstrap.py")
        profile = json.loads((ROOT / "Resonance/params/speed_two_hands.json").read_text(encoding="utf-8"))
        code = next(parameter["serialized"] for parameter in profile if parameter["name"] == "code")
        return bootstrap, root, code

    def test_shipped_profile_builds_from_json_through_real_bootstrap(self):
        with TemporaryDirectory() as directory:
            bootstrap, root, code = self.bootstrap_profile_fixture(directory, include_json=True)
            parsed = []
            with patch.dict(sys.modules, {"emg_runtime_bootstrap": bootstrap}), \
                    patch.object(sys, "path", sys.path.copy()), \
                    patch.dict("os.environ"), \
                    patch("configured_speed.build_configured_speed",
                          side_effect=lambda path, baseline: parsed.append(read_settings(path))) as build:
                exec(compile(code, "speed_two_hands.json:code", "exec"), {})
                build.assert_called_once_with(root / "params/speed_configurator.json",
                                              root / "calib/emg_baseline.json")
            self.assertEqual(parsed, [read_settings(root / "params/speed_configurator.json")])

    def test_shipped_profile_does_not_fall_back_to_txt_without_json(self):
        with TemporaryDirectory() as directory:
            bootstrap, root, code = self.bootstrap_profile_fixture(directory, include_json=False)
            self.assertTrue((root / "params/speed_configurator.txt").is_file())
            with patch.dict(sys.modules, {"emg_runtime_bootstrap": bootstrap}), \
                    patch("configured_speed.build_configured_speed") as build:
                with self.assertRaisesRegex(FileNotFoundError, r"speed_configurator\.json"):
                    exec(compile(code, "speed_two_hands.json:code", "exec"), {})
                build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
