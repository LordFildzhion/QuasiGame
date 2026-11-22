"""Game configuration, API, and actual loopback transport contracts."""
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Bridge.emg_game_bridge import GameBridgePublisher
from Bridge.udp_game_bridge import UDPGameBridge
from Game.API.gameapi import GameAPI
from Game.GameEngine.GameConfig import FishSettings, GameConfig


class GameContractsTests(unittest.TestCase):
    def test_shipped_game_config_loads(self):
        config = GameConfig.load(ROOT / "Game/Config.txt")
        self.assertEqual(config.input.selected_arm, "right")

    def test_difficulty_settings_reject_invalid_divisors_and_bounds(self):
        invalid = ({"speed_multiplier": 0}, {"speed_multiplier": float("nan")},
                   {"slip_strength_threshold_multiplier": 0}, {"max_speed": float("inf")},
                   {"min_slip_strength_threshold": -0.1})
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    FishSettings(**kwargs)

    def test_api_validates_and_preserves_event_metadata(self):
        api = GameAPI()
        event = api.emit_contraction("right", 0.3, sequence=17, timestamp_ns=1234)
        self.assertEqual(api.drain_events(), [event])
        self.assertEqual((event.sequence, event.timestamp_ns), (17, 1234))
        for value in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                api.emit_contraction("right", value)

    def test_invalid_receiver_port_is_rejected_before_socket_creation(self):
        with patch("Bridge.udp_game_bridge.socket.socket") as create_socket:
            for port in (-1, 65536):
                with self.subTest(port=port):
                    with self.assertRaises(ValueError):
                        UDPGameBridge(GameAPI(), port=port)
            create_socket.assert_not_called()

    def test_udp_decoder_rejects_invalid_payloads(self):
        packet = dict(version=2, type="contraction", arm="left", strength=.3, seq=1, timestamp_ns=12)
        self.assertIsNotNone(UDPGameBridge.decode(json.dumps(packet).encode()))
        for changes in ({"strength": float("nan")}, {"seq": 0}, {"arm": "other"}, {"version": 1}):
            self.assertIsNone(UDPGameBridge.decode(json.dumps(packet | changes).encode()))
        for payload in (b"not JSON", b"[]", b"null", b"\xff"):
            self.assertIsNone(UDPGameBridge.decode(payload))

    def test_loopback_preserves_events_and_rejects_duplicates(self):
        api = GameAPI()
        try:
            bridge = UDPGameBridge(api, port=0)
        except PermissionError as exc:
            self.skipTest("Loopback sockets are blocked in this sandbox: " + str(exc))
        publisher = GameBridgePublisher(port=bridge.socket.getsockname()[1])
        try:
            bridge.start()
            publisher.publish_events([SimpleNamespace(arm="left", strength=.3, timestamp_ns=123),
                                      SimpleNamespace(arm="right", strength=.7, timestamp_ns=456)])
            duplicate = dict(version=2, type="contraction", arm="right", strength=.7,
                             seq=publisher.sequence, timestamp_ns=456)
            publisher.sock.sendto(json.dumps(duplicate).encode(), publisher.address)
            deadline = time.monotonic() + 2
            while (bridge.received < 2 or bridge.rejected < 1) and time.monotonic() < deadline:
                time.sleep(.005)
            events = api.drain_events()
            self.assertEqual([(e.arm, e.strength, e.timestamp_ns) for e in events],
                             [("left", .3, 123), ("right", .7, 456)])
            self.assertEqual((bridge.received, bridge.rejected), (2, 1))
        finally:
            publisher.close()
            bridge.close()
        self.assertIsNone(bridge._thread)


if __name__ == "__main__":
    unittest.main()
