"""Model/interface checks for the optional EEG CSP/LDA pipeline, not EMG."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
# Use the shipped pure Python API with this interpreter's native numerical libraries.
sys.path.append(str(ROOT / "Resonance/python/Lib/site-packages"))
sys.path.insert(0, str(ROOT / "Resonance/mulines/src"))

import resonance.events as events
import resonance.internal as internal
import resonance.si as si
from mulines.mu_classifier import EEG_CHANNELS, pipeline


class MuClassifierTests(unittest.TestCase):
    model = ROOT / "Resonance/mulines/resources/classifier_settings.json"

    def prepare(self, fs=1000, channels=67, path=None):
        source = si.Channels(channels=channels, samplingRate=fs, id=1000)
        source.online = True
        internal.pop_queue()
        events.on_prepare(lambda: pipeline(path or self.model), [source])
        return internal.pop_queue()

    def test_model_sampling_rate_must_match_input(self):
        with self.assertRaisesRegex(ValueError, "sampling|rate|частот"):
            self.prepare(fs=500)

    def test_wider_stream_keeps_channel_selection(self):
        commands = self.prepare(channels=80)
        names = [payload.name for command, payload in commands if command == "createOutputStream"]
        self.assertEqual(names, ["probability", "lda_decision"])

    def test_model_dimensions_and_numbers_are_validated(self):
        for key, value in (("spatialW", [[1.0, 2.0]]), ("w_lda", [1.0]), ("b_lda", float("nan"))):
            with self.subTest(key=key):
                model = json.loads(self.model.read_text())
                model[key] = value
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "model.json"
                    path.write_text(json.dumps(model))
                    with self.assertRaises(ValueError):
                        self.prepare(path=path)

    def test_extreme_lda_scores_are_stable_and_not_muscle_force(self):
        self.prepare()
        transforms = [step.call._transform for step in internal.execution_plan._plan
                      if hasattr(step.call, "_transform")]
        probability, decision = transforms
        with np.errstate(over="raise", invalid="raise"):
            for values in (np.array([1e6, -1e6]), np.array([-1e6, 1e6])):
                p = float(np.asarray(probability(values)).item())
                self.assertTrue(0 <= p <= 1)
                self.assertEqual(decision(values), int(p > .5))

    def test_invalid_features_do_not_become_valid_class_zero(self):
        self.prepare()
        transforms = [step.call._transform for step in internal.execution_plan._plan
                      if hasattr(step.call, "_transform")]
        for transform in transforms:
            for value in (np.nan, np.inf, -np.inf):
                with np.errstate(over="raise", invalid="raise"):
                    self.assertTrue(np.isnan(transform(np.array([value, value]))))

    def test_actual_window_pipeline_preserves_output_timestamps(self):
        import resonance.db as db
        self.prepare()
        source = internal.execution_plan._inputs_data[0].SI
        samples = np.random.default_rng(7).normal(0, 1e-6, (2000, 67))
        samples[:, EEG_CHANNELS[0]] += 3e-6 * np.sin(2 * np.pi * 10 * np.arange(2000) / 1000)
        outputs = {}
        for start in range(0, len(samples), 50):
            times = np.arange(start, start + 50, dtype=np.int64) * 1_000_000
            events.on_data_block(db.Channels(source, times, samples[start:start + 50]))
            for command, payload in internal.pop_queue():
                if command == "sendBlockToStream":
                    stream, data = payload
                    outputs.setdefault(stream.name, []).append(data)
        self.assertEqual(set(outputs), {"probability", "lda_decision"})
        for values in outputs.values():
            result = np.concatenate(values)
            times = np.concatenate([value.TS for value in values])
            self.assertEqual(result.shape, (11, 1))
            self.assertTrue(np.isfinite(result).all())
            np.testing.assert_array_equal(times, np.arange(999, 2000, 100) * 1_000_000)
        # Independent batch reference for CSP log-variance and the trained LDA.
        from scipy import signal
        from scipy.special import expit
        model = json.loads(self.model.read_text())
        filtered = (samples[:, EEG_CHANNELS] * 1e6) @ np.asarray(model["spatialW"])
        for coefficients in (model["sos_basic"], model["sos"]):
            if coefficients is not None:
                coefficients = np.asarray(coefficients)
                zi = np.repeat(signal.sosfilt_zi(coefficients)[:, :, None], model["n_components"], axis=2)
                filtered, _ = signal.sosfilt(coefficients, filtered, axis=0, zi=zi)
        features = []
        for start in range(0, 1001, 100):
            variance = np.var(filtered[start:start + 1000], axis=0)
            features.append(np.log(variance / variance.sum()))
        scores = np.asarray(features) @ np.asarray(model["w_lda"]) + model["b_lda"]
        np.testing.assert_allclose(np.concatenate(outputs["probability"]).ravel(), expit(-scores), rtol=1e-12, atol=1e-14)
        np.testing.assert_array_equal(np.concatenate(outputs["lda_decision"]).ravel(), (scores < 0).astype(int))


if __name__ == "__main__":
    unittest.main()
