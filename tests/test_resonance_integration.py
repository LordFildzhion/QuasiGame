import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "Resonance/mulines")]
sys.path.append(str(ROOT / "Resonance/python/Lib/site-packages"))

import numpy as np
import pygame
import resonance.db as db
import resonance.events as events
import resonance.internal as internal
import resonance.si as si
from configured_speed import build_configured_speed
from Bridge.udp_game_bridge import UDPGameBridge
from Game.API.gameapi import GameAPI
from Game.GameEngine.Components.FishController import FishingState
from Game.GameEngine.Scene import Scene
from Game.main import create_game


class ResonanceIntegrationTests(unittest.TestCase):
    def test_plan_to_udp_to_game_preserves_timestamps_and_events(self):
        api = GameAPI()
        try:
            bridge = UDPGameBridge(api, port=0)
        except PermissionError as exc:
            self.skipTest("Loopback sockets are blocked in this sandbox: " + str(exc))
        adapter = None
        try:
            bridge.start()
            with tempfile.TemporaryDirectory() as directory:
                config = json.loads((ROOT / "Resonance/params/speed_configurator.json").read_text(encoding="utf-8-sig"))
                config["bridge"]["port"] = bridge.socket.getsockname()[1]
                config["event_detection"] = {"calibration_seconds": 5.0, "signal_timeout": .3}
                path = Path(directory) / "speed.json"
                with path.open("w", encoding="utf-8") as file:
                    json.dump(config, file)
                source = si.Channels(channels=2, samplingRate=500, id=1000)
                source.online = True
                internal.pop_queue()
                events.on_prepare(lambda: build_configured_speed(path, Path(directory) / "missing.json"), [source])
                commands = internal.pop_queue()
                names = [payload.name for command, payload in commands if command == "createOutputStream"]
                self.assertEqual(names, ["right_tkeo_envelope_uv", "right_contraction_event"])
                adapter = internal.execution_plan._plan[0].call._adapter
                t = np.arange(6000) / 500
                samples = np.random.default_rng(73).normal(0, .15e-6, (len(t), 2))
                for channel, start in ((0, 6.0), (1, 8.0)):
                    rest_envelope = np.where(t < 5.0, .8e-6, .6e-6)
                    envelope = rest_envelope + 3e-6 * ((t >= start) & (t < start + .35))
                    samples[:, channel] += envelope * np.sin(2 * np.pi * 90 * t)
                timestamps = np.rint(t * 1e9).astype(np.int64)
                counts = dict.fromkeys(names, 0)
                outputs = {name: [] for name in names}
                events.on_start()
                for start in range(0, len(t), 50):
                    times = timestamps[start:start + 50]
                    events.on_data_block(db.Channels(source, times, samples[start:start + 50]))
                    for command, payload in internal.pop_queue():
                        if command == "sendBlockToStream":
                            stream, data = payload
                            np.testing.assert_array_equal(data.TS, times)
                            self.assertEqual(data.shape, (50, 1))
                            self.assertTrue(np.isfinite(data).all())
                            counts[stream.name] += len(data)
                            outputs[stream.name].append(np.asarray(data).copy())
                events.on_stop()
                self.assertEqual(list(counts.values()), [len(t), len(t)])
                envelope_uv = np.concatenate(outputs["right_tkeo_envelope_uv"]).ravel()
                pulses = np.concatenate(outputs["right_contraction_event"]).ravel()
                indices = np.flatnonzero(pulses)
                self.assertEqual(len(indices), 2)
                self.assertEqual(pulses[indices[0]], 1.0)
                for index, start_time in zip(indices, (6.0, 8.0)):
                    active = (t >= start_time + .1) & (t < start_time + .3)
                    self.assertGreater(np.median(envelope_uv[active]), np.median(envelope_uv[t < 5]) * 2)
                    self.assertGreaterEqual(timestamps[index], int((start_time + .35 + .3) * 1e9))
                deadline = time.monotonic() + 2
                while bridge.received < 2 and time.monotonic() < deadline:
                    time.sleep(.005)
                self.assertEqual((bridge.received, bridge.rejected), (2, 0))

                loop, hud, emg, fish = create_game(api, arm="right", keyboard=False)
                fish.state = FishingState.HOOKED
                fish.gameObject.position = (.7, .7)
                fish.slip_strength = .5

                class Overlay:
                    frames = 0

                    def draw(self, screen):
                        hud.draw(screen)
                        self.frames += 1
                        if self.frames == 20:
                            loop.running = False

                overlay = Overlay()
                loop.run(overlay)
                self.assertEqual((emg.total_events, fish.escapes, overlay.frames), (2, 1, 20))
                self.assertEqual(emg.last_event.arm, "right")
                self.assertEqual(emg.last_event.timestamp_ns, timestamps[indices[-1]])
                self.assertEqual(emg.last_event.strength, pulses[indices[-1]])
        finally:
            if adapter is not None and adapter.publisher is not None:
                adapter.publisher.close()
            bridge.close()
            pygame.quit()
            Scene.clear()


if __name__ == "__main__":
    unittest.main()
