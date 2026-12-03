"""Convert completed EMG contractions into calibrated game events."""
from __future__ import annotations
from dataclasses import dataclass
import math

@dataclass(frozen=True)
class GameContractionEvent:
    arm: str
    strength: float
    timestamp_ns: int
    peak_rms: float

class ContractionGameCalibrator:
    """Calibrate each hand from N completed contractions, then emit game events."""
    def __init__(self, repetitions: int = 3) -> None:
        if isinstance(repetitions, bool) or int(repetitions) != repetitions or repetitions < 1:
            raise ValueError("calibration repetitions must be a positive integer")
        self.repetitions = int(repetitions)
        self.reset()

    def reset(self) -> None:
        self._active = {"right": False, "left": False}
        self._peak = {"right": 0.0, "left": 0.0}
        self._calibration = {"right": [], "left": []}
        self._reference = {"right": None, "left": None}

    def process(self, arm: str, active: bool, strength: float, timestamp_ns: int):
        if arm not in ("left", "right"):
            raise ValueError("arm must be 'left' or 'right'")
        value = float(strength)
        if not math.isfinite(value) or value < 0:
            raise ValueError("contraction strength must be finite and non-negative")
        active = bool(active)
        if active:
            self._peak[arm] = max(self._peak[arm], value)
        completed = self._active[arm] and not active
        self._active[arm] = active
        if not completed:
            return None
        peak = self._peak[arm]
        self._peak[arm] = 0.0
        if peak <= 0:
            return None
        reference = self._reference[arm]
        if reference is None:
            samples = self._calibration[arm]
            samples.append(peak)
            if len(samples) >= self.repetitions:
                reference = max(samples)
                self._reference[arm] = reference
            return None
        normalized = max(0.0, min(1.0, peak / reference))
        return GameContractionEvent(arm, normalized, int(timestamp_ns), peak)

    def progress(self, arm: str):
        if arm not in ("left", "right"):
            raise ValueError("arm must be 'left' or 'right'")
        return len(self._calibration[arm]), self.repetitions, self._reference[arm]
