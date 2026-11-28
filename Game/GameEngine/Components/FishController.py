from enum import Enum, auto
import math

from pygame import Vector2

from ..Component import Component
from ..GameConfig import FishSettings
from ..Scene import Scene
from ..Time import Time
from .EMGInput import EMGInput
from .Fishingrod import Fishingrod
from ..GameLogger import get_logger, game_time


class FishingState(Enum):
    SWIMMING = auto()
    HOOKED = auto()
    PULLED_OUT = auto()
    SLIPPED_OFF = auto()


class FishController(Component):
    name = "fishcon"

    def __init__(self, game_object, settings: FishSettings, min_to_reel: float = 0.02):
        super().__init__(game_object)
        self.settings = settings
        self.min_to_reel = float(min_to_reel)
        if not math.isfinite(self.min_to_reel) or not 0 <= self.min_to_reel <= 1:
            raise ValueError("min_to_reel must be finite and between 0 and 1")

        self.state = FishingState.SWIMMING
        self.spawn_position = Vector2(game_object.position)
        self.escape_position = Vector2(0, 1)
        self.delay = 0.0
        self.catches = 0
        self.escapes = 0

        self.speed = self.settings.start_speed
        self.slip_strength = self.settings.start_slip_strength_threshold

        self.hook = None
        self.hook_start = None
        self.rod = None
        self.signal = None

    @property
    def status(self) -> str:
        return {
            FishingState.SWIMMING: "Swimming toward hook",
            FishingState.HOOKED: "Hooked: contract gently to reel in",
            FishingState.PULLED_OUT: "Caught! Preparing next fish",
            FishingState.SLIPPED_OFF: "Fish escaped",
        }[self.state]

    def start(self) -> None:
        hook = Scene.findObjectWithTag("hook")
        rod_object = Scene.findObjectWithTag("rod")
        signal_object = Scene.findObjectWithTag("emg")
        if hook is None or rod_object is None or signal_object is None:
            raise RuntimeError("Fishing scene is missing hook, rod or emg object")

        rod = rod_object.getComponent(Fishingrod.name)
        signal = signal_object.getComponent(EMGInput.name)
        if rod is None or signal is None:
            raise RuntimeError("Fishing scene is missing Fishingrod or EMGInput component")

        self.hook = hook
        self.hook_start = Vector2(hook.position)
        self.rod = rod
        self.signal = signal

    def update(self) -> None:
        dt = max(0.0, float(Time.deltaTime))
        if self.state is FishingState.SWIMMING:
            if self.moove(self.hook.position, self.speed * self.settings.slip_speed_multiplier, dt):
                self.state = FishingState.HOOKED
                get_logger().info(
                    "[HOOK] t=%.3fs fish hooked (speed=%.4f, slip_threshold=%.3f)",
                    game_time(), self.speed, self.slip_strength,
                )

        elif self.state is FishingState.HOOKED:
            arrived = self.moove(self.escape_position, self.speed, dt)
            if arrived or (Vector2(self.gameObject.position) - self.escape_position).length() <= self.settings.slip_trigger_distance:
                self._slip_off()

        elif self.state is FishingState.PULLED_OUT:
            self.delay -= dt
            if self.delay <= 0.0:
                self.state = FishingState.SWIMMING
                self.gameObject.position = Vector2(self.spawn_position)

        elif self.state is FishingState.SLIPPED_OFF:
            if self.moove(self.escape_position,
                          self.speed * self.settings.slip_speed_multiplier,
                          dt):
                self.state = FishingState.SWIMMING


        for event in self.signal.events:
            self.wasHooked(event.strength, dt)

        if self.state in (FishingState.HOOKED, FishingState.PULLED_OUT):
            self.hook.position = Vector2(self.gameObject.position)
        else:
            self.hook.position = Vector2(self.hook_start)

    def moove(self, pos, speed: float, dt: float | None = None) -> bool:
        dt = float(Time.deltaTime) if dt is None else float(dt)
        if not math.isfinite(dt) or dt <= 0.0:
            return (Vector2(pos) - Vector2(self.gameObject.position)).length() == 0
        target = Vector2(pos)
        current = Vector2(self.gameObject.position)
        direction = target - current
        distance = direction.length()
        step = max(0.0, speed * dt)
        if distance <= step:
            self.gameObject.position = target
            return True
        if distance > 0:
            self.gameObject.position = current + direction * (step / distance)
        return False

    def wasHooked(self, val: float, dt: float | None = None) -> None:
        if self.state is not FishingState.HOOKED:
            return
        value = float(val)
        if not math.isfinite(value):
            return
        if value > self.slip_strength:
            self._slip_off()
            return

        strength = max(0.0, min(1.0, value))
        if strength < self.min_to_reel:
            return

        reel_speed = (
            (1.0 - strength) * self.settings.reel_speed_multiplier
            + self.settings.min_reel_speed
        )

        dt = max(0.0, float(Time.deltaTime if dt is None else dt))
        step_dt = min(dt, self.settings.reel_impulse_seconds)
        self.moove(self.rod.getEndPod(), reel_speed, step_dt)

        if self.gameObject.position[1] < self.settings.catch_y:
            self.state = FishingState.PULLED_OUT
            self.delay = self.settings.catch_pause_seconds
            self.catches += 1
            old_speed, old_slip = self.speed, self.slip_strength
            self.speed = min(self.settings.max_speed,
                             self.speed * self.settings.speed_multiplier)
            self.slip_strength = max(
                self.settings.min_slip_strength_threshold,
                self.slip_strength * self.settings.slip_strength_threshold_multiplier,
            )
            get_logger().info(
                "[CATCH #%d] t=%.3fs speed %.4f -> %.4f | slip_threshold %.3f -> %.3f",
                self.catches, game_time(),
                old_speed, self.speed, old_slip, self.slip_strength,
            )

    def _slip_off(self) -> None:
        if self.state is FishingState.HOOKED:
            self.state = FishingState.SLIPPED_OFF
            self.escapes += 1

            old_speed = self.speed
            old_slip = self.slip_strength
            self.speed = self.speed / self.settings.speed_multiplier
            self.slip_strength = min(
                1.0, self.slip_strength / self.settings.slip_strength_threshold_multiplier
            )
            get_logger().info(
                "[SLIP #%d] t=%.3fs speed %.4f -> %.4f | slip_threshold %.3f -> %.3f",
                self.escapes, game_time(),
                old_speed, self.speed,
                old_slip, self.slip_strength,
            )

