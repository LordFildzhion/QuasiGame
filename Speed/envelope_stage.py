"""Stage 4: rectification and causal low-pass EMG energy envelope.

The input is the signed TKEO output in V^2. By default negative TKEO
estimates are clipped to zero (not converted to their absolute magnitude),
then a causal Butterworth low-pass filter extracts the slowly varying
activation envelope. Filter state is independent per channel and hand.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi

try:
    from .tkeo_stage import TkeoFrame, _TwoChannelTkeo
except ImportError:
    from tkeo_stage import TkeoFrame, _TwoChannelTkeo


@dataclass(frozen=True)
class EnvelopeConfig:
    cutoff_hz: float = 5.0
    order: int = 2
    rectification: str = "positive"
    enabled: bool = True

    def validate(self, sampling_rate_hz: float) -> None:
        if not math.isfinite(sampling_rate_hz) or sampling_rate_hz <= 0:
            raise ValueError("sampling_rate_hz must be finite and positive")
        if not math.isfinite(self.cutoff_hz) or not 0 < self.cutoff_hz < sampling_rate_hz / 2:
            raise ValueError("cutoff_hz must be strictly between 0 and Nyquist")
        if type(self.order) is not int or not 1 <= self.order <= 10:
            raise ValueError("filter order must be an integer from 1 to 10")
        if self.rectification not in ("positive", "absolute"):
            raise ValueError("rectification must be 'positive' or 'absolute'")


@dataclass(frozen=True)
class HandEnvelopeSignal:
    tkeo_v2: np.ndarray
    rectified_v2: np.ndarray
    envelope_v2: np.ndarray
    enabled: bool
    envelope_applied: bool


@dataclass(frozen=True)
class EnvelopeFrame:
    right: HandEnvelopeSignal
    left: HandEnvelopeSignal


class _TwoChannelEnvelope:
    def __init__(self, sampling_rate_hz: float, config: EnvelopeConfig) -> None:
        config.validate(sampling_rate_hz)
        self.config = config
        self.sos = butter(
            config.order, config.cutoff_hz,
            btype="lowpass", fs=sampling_rate_hz, output="sos",
        )
        self.reset()

    def reset(self) -> None:
        self._zi: list[np.ndarray | None] = [None, None]

    def process(self, samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        data = _TwoChannelTkeo.validate(samples)
        if self.config.rectification == "positive":
            rectified = np.maximum(data, 0.0)
        else:
            rectified = np.abs(data)

        envelope = np.empty_like(rectified)
        for channel in range(2):
            zi = self._zi[channel]
            if zi is None:
                zi = np.zeros((self.sos.shape[0], 2), dtype=np.float64)
            filtered, self._zi[channel] = sosfilt(self.sos, rectified[:, channel], zi=zi)
            # A causal low-pass can produce tiny negative round-off at a
            # block boundary. An energy envelope is mathematically non-negative.
            if not np.isfinite(filtered).all():
                raise ValueError("envelope filter produced a non-finite value")
            envelope[:, channel] = np.maximum(filtered, 0.0)
        return rectified, envelope


class PerHandEnvelopeStage:
    """Build independent flexor/extensor envelopes for right and left hands."""

    def __init__(self, sampling_rate_hz: float, config: EnvelopeConfig | None = None) -> None:
        self.sampling_rate_hz = float(sampling_rate_hz)
        self.config = config or EnvelopeConfig()
        self.config.validate(self.sampling_rate_hz)
        self._right = _TwoChannelEnvelope(self.sampling_rate_hz, self.config)
        self._left = _TwoChannelEnvelope(self.sampling_rate_hz, self.config)

    def reset(self) -> None:
        self._right.reset()
        self._left.reset()

    def process(self, frame: TkeoFrame) -> EnvelopeFrame:
        results = []
        for hand, state in ((frame.right, self._right), (frame.left, self._left)):
            raw = _TwoChannelTkeo.validate(hand.tkeo_v2)
            if not hand.enabled:
                state.reset()
                rectified = np.zeros_like(raw)
                envelope = np.zeros_like(raw)
            elif self.config.enabled:
                rectified, envelope = state.process(raw)
            else:
                state.reset()
                rectified = raw.copy()
                envelope = raw.copy()
            results.append(HandEnvelopeSignal(
                tkeo_v2=raw.copy(),
                rectified_v2=rectified,
                envelope_v2=envelope,
                enabled=hand.enabled,
                envelope_applied=bool(hand.enabled and self.config.enabled),
            ))
        return EnvelopeFrame(right=results[0], left=results[1])
