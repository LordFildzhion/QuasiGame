from dataclasses import replace
from pathlib import Path
import sys
import time
import unittest

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "Resonance/mulines")]

from Bridge.udp_game_bridge import UDPGameBridge
from Game.API.gameapi import GameAPI
from configured_speed import ConfiguredSpeedProcessor, make_filter, read_settings, validate_settings


class PairedTKEOTests(unittest.TestCase):
    def setUp(self):
        self.settings = read_settings(ROOT / "Resonance/params/speed_configurator.json")

    def processor(self, **options):
        settings = replace(self.settings, **({"bridge_enabled": False} | options))
        validate_settings(settings)
        processor = ConfiguredSpeedProcessor(settings, ROOT / "unused-baseline.json")
        processor.prepare(500, 2)
        return processor

    def test_analytic_sine_and_independent_sensors(self):
        t = np.arange(1500) / 500
        config = make_filter(self.settings)
        band = signal.butter(config.order, [config.low_hz, config.high_hz], fs=500,
                             btype="bandpass", output="sos")
        notch = signal.iirnotch(config.notch_hz, config.notch_q, fs=500)
        for freq in (75., 120.):
            omega = 2 * np.pi * freq / 500
            x = 4e-6 * np.sin(2 * np.pi * freq * t)
            _, band_gain = signal.sosfreqz(band, worN=[omega])
            _, notch_gain = signal.freqz(*notch, worN=[omega])
            expected = 4e-6 * abs(band_gain[0] * notch_gain[0] * np.sin(omega))
            for a, b in ((1, 0), (0, 1), (1, 1), (1, -1)):
                with self.subTest(freq=freq, a=a, b=b):
                    samples = np.column_stack((a*x, b*x))
                    _, envelope = self.processor().process_with_envelope(samples, None)
                    np.testing.assert_allclose(envelope[-100:, 1], expected*(abs(a)+abs(b))/2,
                                               rtol=1e-5, atol=1e-13)
                    self.assertFalse(envelope[:, 0].any())

    def test_units_block_boundaries_and_discontinuities(self):
        x = np.random.default_rng(7).normal(0, 1e-6, (1400, 2))
        t = np.arange(len(x), dtype=np.int64) * 2_000_000
        t[600:] += 1_000_000_000
        x[800, 0] = np.nan
        _, whole = self.processor().process_with_envelope(x, t)
        p = self.processor(input_units="uV")
        cuts = [0, 1, 2, 128, 599, 600, 601, 800, 801, 802, len(x)]
        blocks = [p.process_with_envelope(x[a:b]*1e6, t[a:b])[1] for a, b in zip(cuts, cuts[1:])]
        np.testing.assert_allclose(np.concatenate(blocks), whole, rtol=1e-12, atol=1e-18)
        self.assertTrue(np.isnan(whole[800, 1]))
        for start, end in ((600, 800), (801, len(x))):
            _, fresh = self.processor().process_with_envelope(x[start:end], t[start:end])
            np.testing.assert_array_equal(whole[start:end], fresh)
            self.assertFalse(whole[start:start+2, 1].any())

    def test_pair_configuration(self):
        for options in ({"left_channel": 1}, {"secondary_channel": 2}, {"secondary_channel": 0},
                        {"secondary_channel": -1}, {"threshold_mode": "baseline"}, {"filter_method": "???"},
                        {"filter_method": "rms"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.processor(**options)
        with self.assertRaisesRegex(ValueError, "require channel 3"):
            self.processor(secondary_channel=3)
        x = np.random.default_rng(19).normal(0, 1e-6, (500, 2))
        _, left = self.processor(left_channel=2, right_channel=0).process_with_envelope(x, None)
        _, right = self.processor().process_with_envelope(x, None)
        np.testing.assert_array_equal(left, right[:, ::-1])

    def test_two_sensors_send_single_arm_events_to_game_api(self):
        api = GameAPI()
        try:
            receiver = UDPGameBridge(api, port=0)
        except PermissionError as exc:
            self.skipTest(str(exc))
        self.addCleanup(receiver.close)
        receiver.start()
        p = self.processor(bridge_enabled=True, bridge_port=receiver.socket.getsockname()[1])
        self.addCleanup(p.publisher.close)
        t = np.arange(6500) / 500
        times = np.rint(t * 1e9).astype(np.int64)
        carrier = np.sin(2*np.pi*90*t)
        rest = np.where(t < 5, .8e-6, .4e-6)
        x = np.column_stack((rest * carrier, -rest * carrier))
        for start, sensors in ((6, (0,)), (8, (1,)), (10, (0, 1))):
            active = (t >= start) & (t < start+.3)
            for sensor in sensors:
                x[active, sensor] += (1 if sensor == 0 else -1)*4e-6*carrier[active]
        pulses = np.concatenate([p.process(x[a:a+37], times[a:a+37]) for a in range(0, len(t), 37)])
        rows = np.flatnonzero(pulses[:, 1])
        self.assertFalse(pulses[:, 0].any())
        self.assertEqual(len(rows), 3)
        np.testing.assert_array_equal(np.floor(t[rows]), [6, 8, 10])
        deadline = time.monotonic() + 2
        while receiver.received < len(rows) and time.monotonic() < deadline:
            time.sleep(.005)
        events = api.drain_events()
        self.assertEqual([event.arm for event in events], ["right"] * 3)
        np.testing.assert_array_equal([event.timestamp_ns for event in events], times[rows])
        np.testing.assert_allclose([event.strength for event in events], pulses[rows, 1])
