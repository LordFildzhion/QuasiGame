"""Stage 3: streaming Teager-Kaiser energy operator for two-channel EMG.

The discrete operator is Psi[x[n]] = x[n]**2 - x[n-1] * x[n+1].
A causal stream computes the value for the centre sample when the following
sample arrives, so the output is delayed by one sample. The first two output
positions after reset are zero because a complete three-sample window is not
yet available. Signed values are preserved; this stage does not rectify.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

try:
    from .filtering_stage import FilteredFrame
except ImportError:
    from filtering_stage import FilteredFrame


@dataclass(frozen=True)
class TkeoConfig:
    enabled: bool = True


@dataclass(frozen=True)
class HandTkeoSignal:
    filtered_v: np.ndarray
    tkeo_v2: np.ndarray
    enabled: bool
    tkeo_applied: bool


@dataclass(frozen=True)
class TkeoFrame:
    right: HandTkeoSignal
    left: HandTkeoSignal


class _TwoChannelTkeo:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._previous = np.zeros((2, 2), dtype=np.float64)
        self._ready = np.zeros(2, dtype=bool)

    @staticmethod
    def validate(samples: np.ndarray) -> np.ndarray:
        data = np.asarray(samples, dtype=np.float64)
        if data.ndim != 2 or data.shape[1] != 2:
            raise ValueError("hand samples must have shape [samples, 2] in [flexor, extensor] order")
        if data.shape[0] == 0:
            raise ValueError("hand sample block must not be empty")
        if not np.isfinite(data).all():
            raise ValueError("hand samples must contain only finite values")
        return data

    def process(self, samples: np.ndarray) -> np.ndarray:
        data = self.validate(samples)
        output = np.zeros_like(data)
        for index, sample in enumerate(data):
            for channel in range(2):
                if self._ready[channel]:
                    previous2, previous1 = self._previous[channel]
                    output[index, channel] = previous1 * previous1 - previous2 * sample[channel]
                    self._previous[channel, 0] = previous1
                    self._previous[channel, 1] = sample[channel]
                else:
                    # Keep the first two samples until a full three-point
                    # window exists. The first valid result is emitted at n=2.
                    if self._previous[channel, 0] == 0.0 and self._previous[channel, 1] == 0.0:
                        self._previous[channel, 1] = sample[channel]
                        self._ready[channel] = True
                    else:
                        self._previous[channel, 0] = self._previous[channel, 1]
                        self._previous[channel, 1] = sample[channel]
                        self._ready[channel] = True
        return output


class PerHandTkeoStage:
    """Apply independent streaming TKEO state to each hand and sensor channel."""

    def __init__(self, config: TkeoConfig | None = None) -> None:
        self.config = config or TkeoConfig()
        self._right = _TwoChannelTkeo()
        self._left = _TwoChannelTkeo()

    def reset(self) -> None:
        self._right.reset()
        self._left.reset()

    def process(self, frame: FilteredFrame) -> TkeoFrame:
        results = []
        for hand, state in ((frame.right, self._right), (frame.left, self._left)):
            raw = _TwoChannelTkeo.validate(hand.filtered_v)
            if not hand.enabled:
                state.reset()
                values = np.zeros_like(raw)
            elif self.config.enabled:
                values = state.process(raw)
            else:
                state.reset()
                values = raw.copy()
            results.append(HandTkeoSignal(
                filtered_v=raw.copy(),
                tkeo_v2=values,
                enabled=hand.enabled,
                tkeo_applied=bool(hand.enabled and self.config.enabled),
            ))
        return TkeoFrame(right=results[0], left=results[1])
