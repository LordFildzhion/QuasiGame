import unittest
import numpy as np

from Speed.pipeline import InputLayout, InputRouter, SensorPair, layout_from_dict


class InputRouterTests(unittest.TestCase):
    def setUp(self):
        self.layout = InputLayout(
            500.0, "uV",
            right=SensorPair(flexor=66, extensor=67),
            left=SensorPair(flexor=68, extensor=69),
        )
        self.router = InputRouter(self.layout)

    def test_routes_four_independent_channels_to_two_hand_pairs(self):
        raw = np.zeros((4, 69), dtype=float)
        raw[:, 65] = [1, 2, 3, 4]
        raw[:, 66] = [10, 20, 30, 40]
        raw[:, 67] = [100, 200, 300, 400]
        raw[:, 68] = [1000, 2000, 3000, 4000]
        ts = np.array([1, 2, 3, 4], dtype=np.int64)
        frame = self.router.process(raw, ts)
        np.testing.assert_allclose(frame.right.samples_v[:, 0], raw[:, 65] * 1e-6)
        np.testing.assert_allclose(frame.right.samples_v[:, 1], raw[:, 66] * 1e-6)
        np.testing.assert_allclose(frame.left.samples_v[:, 0], raw[:, 67] * 1e-6)
        np.testing.assert_allclose(frame.left.samples_v[:, 1], raw[:, 68] * 1e-6)
        np.testing.assert_array_equal(frame.timestamps_ns, ts)
        self.assertTrue(frame.right.enabled and frame.left.enabled)

    def test_disabled_hand_is_explicit_and_zero_filled(self):
        router = InputRouter(InputLayout(500, "V", SensorPair(66, 67), SensorPair(0, 0)))
        frame = router.process(np.ones((3, 67)), np.array([1, 2, 3], dtype=np.int64))
        self.assertFalse(frame.left.enabled)
        np.testing.assert_array_equal(frame.left.samples_v, np.zeros((3, 2)))

    def test_rejects_too_few_source_channels(self):
        with self.assertRaisesRegex(ValueError, "requires channel 69"):
            self.router.process(np.zeros((10, 66)), np.arange(10, dtype=np.int64))

    def test_rejects_nan_instead_of_creating_a_gap(self):
        raw = np.zeros((3, 69))
        raw[1, 65] = np.nan
        with self.assertRaisesRegex(ValueError, "NaN or infinity"):
            self.router.process(raw, np.arange(3, dtype=np.int64))

    def test_rejects_non_monotonic_timestamps(self):
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            self.router.process(np.zeros((3, 69)), np.array([1, 3, 2], dtype=np.int64))

    def test_rejects_wrong_sample_rate(self):
        with self.assertRaisesRegex(ValueError, "does not match configured"):
            self.router.process(np.zeros((3, 69)), np.arange(3, dtype=np.int64), 1000)

    def test_rejects_half_configured_hand(self):
        with self.assertRaisesRegex(ValueError, "configure both sensors"):
            InputRouter(InputLayout(500, "V", SensorPair(66, 0), SensorPair(0, 0)))

    def test_rejects_complex_source_data(self):
        with self.assertRaisesRegex(TypeError, "real numeric"):
            self.router.process(np.ones((3, 69), dtype=complex), np.arange(3, dtype=np.int64))

    def test_rejects_duplicate_channel_assignment(self):
        layout = InputLayout(500, "V", SensorPair(66, 67), SensorPair(67, 68))
        with self.assertRaisesRegex(ValueError, "more than one sensor"):
            InputRouter(layout)

    def test_loads_explicit_hand_channel_layout(self):
        config = {
            "source": {"sampling_rate_hz": 500, "input_units": "V"},
            "hands": {
                "right": {"flexor": 66, "extensor": 67},
                "left": {"flexor": 68, "extensor": 69},
            },
        }
        layout = layout_from_dict(config)
        self.assertEqual((layout.right.flexor, layout.right.extensor), (66, 67))
        self.assertEqual((layout.left.flexor, layout.left.extensor), (68, 69))


if __name__ == "__main__":
    unittest.main()
