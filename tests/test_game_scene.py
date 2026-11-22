"""Actual headless rendering/game checks and focused integration lifetime checks."""
from collections import defaultdict
from dataclasses import replace
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pygame
from Game.API.gameapi import GameAPI
from Game.GameEngine.GameConfig import GameConfig, InputSettings
from Game.GameEngine.Scene import Scene
from Game.GameEngine.Time import Time
from Game.GameEngine.Components.FishController import FishingState
from Game.GameEngine.Components.Sprite import Sprite
from Game.main import create_game
from Integration import run_game


class GameSceneTests(unittest.TestCase):
    def setUp(self):
        self.api = GameAPI()
        config = GameConfig.load(ROOT / "Game/Config.txt")
        config = replace(config, signal=replace(config.signal, debug=False))
        self.loop, self.hud, self.emg, self.fish = create_game(self.api, config)
        self.components = [component for obj in Scene.objects for component in obj.components.values()]
        for component in self.components:
            component.start()

    def tearDown(self):
        pygame.quit()
        Scene.clear()

    def frame(self):
        Time.update(16)
        for component in self.components:
            component.update()
        self.loop.renderer.draw_scene()
        self.hud.draw(self.loop.renderer.screen)
        self.loop.renderer.present()

    def test_one_contraction_moves_fish_only_once(self):
        self.fish.state = FishingState.HOOKED
        self.fish.gameObject.position = (.7, .7)
        self.api.emit_contraction("right", .3)
        self.frame()
        pulled_y = self.fish.gameObject.position.y
        self.assertLess(pulled_y, .7)
        self.frame()
        self.assertGreater(self.fish.gameObject.position.y, pulled_y)
        self.assertEqual(self.emg.total_events, 1)

    def test_keyboard_hold_does_not_repeat_events(self):
        self.emg.demo = True
        keys = defaultdict(bool)
        with patch.object(pygame.key, "get_pressed", return_value=keys):
            keys[pygame.K_SPACE] = True
            for _ in range(5):
                self.frame()
            self.assertEqual(self.emg.total_events, 1)
            keys[pygame.K_SPACE] = False
            self.frame()
            keys[pygame.K_SPACE] = True
            self.frame()
            self.assertEqual(self.emg.total_events, 2)

    def test_repeated_identical_sprite_resize_preserves_pixels(self):
        sprite = next(obj.components[Sprite.name] for obj in Scene.objects if Sprite.name in obj.components)
        before = pygame.image.tobytes(sprite.image, "RGBA")
        for _ in range(4):
            sprite.resize(sprite.width, sprite.height)
        self.assertEqual(pygame.image.tobytes(sprite.image, "RGBA"), before)

    def test_unchanged_sprite_size_does_not_rescale(self):
        sprite = next(obj.components[Sprite.name] for obj in Scene.objects if Sprite.name in obj.components)
        with patch.object(pygame.transform, "smoothscale", wraps=pygame.transform.smoothscale) as scale:
            sprite.resize(sprite.width, sprite.height)
            scale.assert_not_called()
            sprite.resize(sprite.width, sprite.height * 1.25)
            scale.assert_called_once()

    def test_scene_pixels_match_original_rotation_path(self):
        size = self.loop.renderer.buffer_size
        expected = pygame.Surface((size, size)).convert()
        expected.fill((20, 30, 50))
        for obj in Scene.objects:
            sprite = obj.components.get(Sprite.name)
            if sprite is not None:
                rotated = pygame.transform.rotate(sprite.image, obj.rotation)
                rect = rotated.get_rect(center=(obj.position[0] * size, obj.position[1] * size))
                expected.blit(rotated, rect)
        self.loop.renderer.draw_scene()
        self.assertEqual(pygame.image.tobytes(self.loop.renderer.buffer, "RGB"), pygame.image.tobytes(expected, "RGB"))


class IntegrationLifetimeTests(unittest.TestCase):
    def test_keyboard_in_config_does_not_open_udp(self):
        config = replace(GameConfig(), input=InputSettings(keyboard=True))
        loop = Mock()
        with patch.object(sys, "argv", ["run_game"]), \
             patch.object(run_game.GameConfig, "load", return_value=config), \
             patch.object(run_game, "UDPGameBridge") as receiver, \
             patch.object(run_game, "create_game", return_value=(loop, None, None, None)):
            run_game.main()
        receiver.assert_not_called()
        loop.run.assert_called_once_with(None)

    def test_bridge_is_closed_if_scene_fails(self):
        bridge = Mock()
        with patch.object(sys, "argv", ["run_game"]), \
             patch.object(run_game.GameConfig, "load", return_value=GameConfig()), \
             patch.object(run_game, "UDPGameBridge", return_value=bridge), \
             patch.object(run_game, "create_game", side_effect=FileNotFoundError("missing image")):
            with self.assertRaises(FileNotFoundError):
                run_game.main()
        bridge.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
