import unittest

from Speed.game_events import ContractionGameCalibrator


class ContractionGameCalibratorTests(unittest.TestCase):
    def cycle(self, calibrator, arm, peak, start):
        calibrator.process(arm, True, peak, start)
        return calibrator.process(arm, False, 0.0, start + 1)

    def test_calibrates_three_repetitions_then_emits_normalized_event(self):
        calibrator = ContractionGameCalibrator(repetitions=3)
        self.assertIsNone(self.cycle(calibrator, "right", 2.0, 10))
        self.assertIsNone(self.cycle(calibrator, "right", 3.0, 20))
        self.assertIsNone(self.cycle(calibrator, "right", 2.5, 30))
        self.assertEqual(calibrator.progress("right"), (3, 3, 3.0))

        event = self.cycle(calibrator, "right", 1.5, 40)
        self.assertEqual(event.arm, "right")
        self.assertAlmostEqual(event.strength, 0.5)
        self.assertEqual(event.timestamp_ns, 41)
        self.assertAlmostEqual(event.peak_rms, 1.5)

    def test_hands_calibrate_independently(self):
        calibrator = ContractionGameCalibrator(repetitions=1)
        self.assertIsNone(self.cycle(calibrator, "right", 4.0, 1))
        self.assertIsNone(self.cycle(calibrator, "left", 2.0, 2))
        self.assertEqual(calibrator.progress("right")[2], 4.0)
        self.assertEqual(calibrator.progress("left")[2], 2.0)
        right = self.cycle(calibrator, "right", 2.0, 3)
        left = self.cycle(calibrator, "left", 1.0, 4)
        self.assertAlmostEqual(right.strength, 0.5)
        self.assertAlmostEqual(left.strength, 0.5)

    def test_no_event_while_idle_or_during_contraction(self):
        calibrator = ContractionGameCalibrator(repetitions=1)
        self.assertIsNone(calibrator.process("right", False, 0.0, 1))
        self.assertIsNone(calibrator.process("right", True, 3.0, 2))
        self.assertIsNone(calibrator.process("right", True, 2.0, 3))
        self.assertIsNone(self.cycle(calibrator, "right", 3.0, 4))
        self.assertIsNone(calibrator.process("right", False, 0.0, 6))
        event = self.cycle(calibrator, "right", 1.5, 7)
        self.assertAlmostEqual(event.strength, 0.5)

    def test_rejects_invalid_configuration_and_values(self):
        with self.assertRaises(ValueError):
            ContractionGameCalibrator(0)
        calibrator = ContractionGameCalibrator()
        with self.assertRaises(ValueError):
            calibrator.process("right", True, float("nan"), 1)


if __name__ == "__main__":
    unittest.main()
