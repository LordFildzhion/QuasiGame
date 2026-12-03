"""Stage 1: optional per-hand common-component suppression.

Each hand owns an independent two-channel NLMS canceller. Within a hand,
flexor and extensor are mutual references; left and right hands never share
adaptive state. The stage is opt-in because correlated muscle activity can
also be useful EMG.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

try:
    from .common_mode import CommonModeCanceller
    from .pipeline import HandInput, InputFrame
except ImportError:
    from common_mode import CommonModeCanceller
    from pipeline import HandInput, InputFrame


@dataclass(frozen=True)
class HandSignalStages:
    raw_v: np.ndarray
    common_mode_cancelled_v: np.ndarray
    enabled: bool
    cancellation_applied: bool


@dataclass(frozen=True)
class CommonModeFrame:
    timestamps_ns: np.ndarray
    right: HandSignalStages
    left: HandSignalStages
    sampling_rate_hz: float


class PerHandCommonModeStage:
    """Apply independent flexor/extensor NLMS cancellation to each hand."""

    def __init__(self, sampling_rate_hz: float, *, enabled: bool = False,
                 algorithm: str = "car", car_strength: float = 0.5,
                 filter_length_ms: float = 120.0, adaptation_rate: float = 0.015,
                 reference_mean_seconds: float = 0.5) -> None:
        self.sampling_rate_hz = float(sampling_rate_hz)
        algorithm = str(algorithm).strip().lower()
        if algorithm not in ("car", "nlms"):
            raise ValueError("common-mode algorithm must be 'car' or 'nlms'")
        if not np.isfinite(car_strength) or not 0.0 <= float(car_strength) <= 1.0:
            raise ValueError("CAR strength must be finite and between 0 and 1")
        self.algorithm = algorithm
        self.car_strength = float(car_strength)
        self._options = {
            "filter_length_ms": filter_length_ms,
            "adaptation_rate": adaptation_rate,
            "reference_mean_seconds": reference_mean_seconds,
        }
        self._enabled = bool(enabled)
        self._right = self._new_canceller()
        self._left = self._new_canceller()

    def _new_canceller(self) -> CommonModeCanceller:
        return CommonModeCanceller(self.sampling_rate_hz, **self._options)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        value = bool(enabled)
        if value != self._enabled:
            self._enabled = value
            self.reset()

    def reset(self) -> None:
        self._right.reset()
        self._left.reset()

    def _process_hand(self, hand: HandInput, canceller: CommonModeCanceller,
                      enabled: bool) -> HandSignalStages:
        raw = np.asarray(hand.samples_v, dtype=np.float64)
        if raw.ndim != 2 or raw.shape[1] != 2:
            raise ValueError("each hand input must have shape [samples, 2] in [flexor, extensor] order")
        if not hand.enabled:
            return HandSignalStages(raw.copy(), np.zeros_like(raw), False, False)
        if not enabled:
            return HandSignalStages(raw.copy(), raw.copy(), True, False)
        if self.algorithm == "nlms":
            cleaned = canceller.process(raw, raw[:, ::-1].copy())
        else:
            # Common-average reference: subtract a configurable fraction of
            # the instantaneous same-polarity component shared by both EMG
            # channels. The differential component remains.
            common = np.mean(raw, axis=1, keepdims=True)
            cleaned = raw - self.car_strength * common
        return HandSignalStages(raw.copy(), cleaned, True, True)

    def process(self, frame: InputFrame) -> CommonModeFrame:
        if not np.isclose(float(frame.sampling_rate_hz), self.sampling_rate_hz,
                          atol=0.05, rtol=0):
            raise ValueError("InputFrame sampling rate does not match common-mode stage")
        return CommonModeFrame(
            timestamps_ns=np.asarray(frame.timestamps_ns).copy(),
            right=self._process_hand(frame.right, self._right, self._enabled),
            left=self._process_hand(frame.left, self._left, self._enabled),
            sampling_rate_hz=self.sampling_rate_hz,
        )
