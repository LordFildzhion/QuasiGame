"""Stage 5: adaptive CFAR-style double-threshold EMG contraction detector.

Input: Stage 4 low-pass energy envelope in V^2, shape [samples, 2] per hand.
The detector uses a robust rolling rest baseline (median + scaled MAD), separate
on/off thresholds, consecutive-sample confirmation, and a refractory interval.
Baseline updates are frozen around candidate contractions and during activity.

The first baseline_seconds of each enabled channel are treated as rest/calibration
data. Keep the muscle relaxed during startup. This is a causal streaming detector.
It emits one hand-level onset event when either muscle activates, while retaining
channel-level activity for diagnostics and future game mechanics.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

import numpy as np

try:
    from .envelope_stage import EnvelopeFrame
except ImportError:
    from envelope_stage import EnvelopeFrame


@dataclass(frozen=True)
class DetectorConfig:
    baseline_seconds: float = 1.0
    onset_sigma: float = 4.0
    offset_sigma: float = 2.0
    min_threshold_v2: float = 1e-12
    min_on_ms: float = 25.0
    min_off_ms: float = 60.0
    refractory_ms: float = 100.0
    enabled: bool = True

    def validate(self, sampling_rate_hz: float) -> None:
        if not math.isfinite(sampling_rate_hz) or sampling_rate_hz <= 0:
            raise ValueError("sampling_rate_hz must be finite and positive")
        if not math.isfinite(self.baseline_seconds) or self.baseline_seconds <= 0:
            raise ValueError("baseline_seconds must be finite and positive")
        if not math.isfinite(self.onset_sigma) or self.onset_sigma <= 0:
            raise ValueError("onset_sigma must be finite and positive")
        if not math.isfinite(self.offset_sigma) or not 0 < self.offset_sigma < self.onset_sigma:
            raise ValueError("offset_sigma must be positive and lower than onset_sigma")
        if not math.isfinite(self.min_threshold_v2) or self.min_threshold_v2 < 0:
            raise ValueError("min_threshold_v2 must be finite and non-negative")
        for name, value, allow_zero in (
            ("min_on_ms", self.min_on_ms, False),
            ("min_off_ms", self.min_off_ms, False),
            ("refractory_ms", self.refractory_ms, True),
        ):
            if not math.isfinite(value) or value < 0 or (not allow_zero and value == 0):
                raise ValueError(f"{name} must be finite and {'non-negative' if allow_zero else 'positive'}")


@dataclass(frozen=True)
class ContractionEvent:
    hand: str
    onset_sample: int
    active_channels: tuple[str, ...]


@dataclass(frozen=True)
class HandDetection:
    active: np.ndarray
    onset: np.ndarray
    offset: np.ndarray
    channel_active: np.ndarray
    threshold_high_v2: np.ndarray
    threshold_low_v2: np.ndarray
    enabled: bool
    ready: bool
    events: tuple[ContractionEvent, ...]


@dataclass(frozen=True)
class DetectionFrame:
    right: HandDetection
    left: HandDetection


class _ChannelDetector:
    """One-channel adaptive detector with a robust rolling quiet baseline."""

    def __init__(self, sampling_rate_hz: float, config: DetectorConfig) -> None:
        self.fs = float(sampling_rate_hz)
        self.config = config
        self.baseline_size = max(3, int(round(config.baseline_seconds * self.fs)))
        self.min_on = max(1, int(math.ceil(config.min_on_ms * self.fs / 1000.0)))
        self.min_off = max(1, int(math.ceil(config.min_off_ms * self.fs / 1000.0)))
        self.refractory = max(0, int(math.ceil(config.refractory_ms * self.fs / 1000.0)))
        self.reset()

    def reset(self) -> None:
        self._baseline: deque[float] = deque(maxlen=self.baseline_size)
        self.active = False
        self._candidate_start: int | None = None
        self._candidate_count = 0
        self._below_count = 0
        self._refractory_until = 0

    @property
    def ready(self) -> bool:
        return len(self._baseline) == self.baseline_size

    def _thresholds(self) -> tuple[float, float]:
        values = np.fromiter(self._baseline, dtype=np.float64, count=len(self._baseline))
        median = float(np.median(values))
        mad = float(np.median(np.abs(values - median)))
        robust_sigma = 1.4826 * mad
        high = median + max(self.config.onset_sigma * robust_sigma,
                            self.config.min_threshold_v2)
        low = median + max(self.config.offset_sigma * robust_sigma,
                           self.config.min_threshold_v2 * 0.5)
        return high, min(low, high)

    def process_sample(self, value: float, sample_index: int) -> tuple[bool, bool, bool, float, float, int | None]:
        if not math.isfinite(value) or value < 0:
            raise ValueError("envelope samples must be finite and non-negative")

        if not self.ready:
            self._baseline.append(float(value))
            return False, False, False, 0.0, 0.0, None

        high, low = self._thresholds()
        onset = False
        offset = False
        onset_index = None

        if self.active:
            if value <= low:
                self._below_count += 1
                if self._below_count >= self.min_off:
                    self.active = False
                    offset = True
                    self._refractory_until = sample_index + self.refractory
                    self._below_count = 0
            else:
                self._below_count = 0
        else:
            if self._candidate_count > 0:
                if value >= high:
                    self._candidate_count += 1
                else:
                    self._candidate_count = 0
                    self._candidate_start = None
                    if value <= low and sample_index >= self._refractory_until:
                        self._baseline.append(float(value))
            elif value >= high and sample_index >= self._refractory_until:
                self._candidate_start = sample_index
                self._candidate_count = 1
            elif value <= low and sample_index >= self._refractory_until:
                self._baseline.append(float(value))

            if self._candidate_count >= self.min_on:
                self.active = True
                onset = True
                onset_index = self._candidate_start
                self._candidate_count = 0
                self._candidate_start = None

        return self.active, onset, offset, high, low, onset_index


class _HandDetector:
    def __init__(self, hand: str, sampling_rate_hz: float, config: DetectorConfig) -> None:
        self.hand = hand
        self.channels = (
            _ChannelDetector(sampling_rate_hz, config),
            _ChannelDetector(sampling_rate_hz, config),
        )

    def reset(self) -> None:
        for channel in self.channels:
            channel.reset()

    def process(self, envelope_v2: np.ndarray, enabled: bool, start_index: int,
                config_enabled: bool) -> HandDetection:
        values = np.asarray(envelope_v2, dtype=np.float64)
        if values.ndim != 2 or values.shape[1] != 2:
            raise ValueError("hand envelope must have shape [samples, 2] in [flexor, extensor] order")
        if values.shape[0] == 0:
            raise ValueError("hand envelope block must not be empty")

        n = len(values)
        active_out = np.zeros(n, dtype=bool)
        onset_out = np.zeros(n, dtype=bool)
        offset_out = np.zeros(n, dtype=bool)
        channel_out = np.zeros((n, 2), dtype=bool)
        high_out = np.zeros((n, 2), dtype=np.float64)
        low_out = np.zeros((n, 2), dtype=np.float64)
        events: list[ContractionEvent] = []

        if not enabled or not config_enabled:
            # Upstream bypasses can legitimately pass a signed signal here
            # (for example, TKEO when envelope extraction is disabled).
            # The detector is inactive in that configuration, so do not
            # apply energy-envelope constraints to data it will not consume.
            self.reset()
            return HandDetection(active_out, onset_out, offset_out, channel_out,
                                 high_out, low_out, enabled, False, ())

        if not np.isfinite(values).all() or np.any(values < 0):
            raise ValueError("hand envelope must contain only finite non-negative values")

        for i in range(n):
            previous_hand_active = any(ch.active for ch in self.channels)
            onset_indices: list[int] = []
            for ch_index, detector in enumerate(self.channels):
                active, onset, _, high, low, onset_index = detector.process_sample(
                    float(values[i, ch_index]), start_index + i
                )
                channel_out[i, ch_index] = active
                high_out[i, ch_index] = high
                low_out[i, ch_index] = low
                if onset and onset_index is not None:
                    onset_indices.append(onset_index)

            hand_active = bool(np.any(channel_out[i]))
            active_out[i] = hand_active
            if not previous_hand_active and hand_active:
                onset_out[i] = True
                active_channels = tuple(
                    name for name, is_active in zip(("flexor", "extensor"), channel_out[i])
                    if is_active
                )
                events.append(ContractionEvent(
                    hand=self.hand,
                    onset_sample=min(onset_indices) if onset_indices else start_index + i,
                    active_channels=active_channels,
                ))
            elif previous_hand_active and not hand_active:
                offset_out[i] = True

        ready = all(channel.ready for channel in self.channels)
        return HandDetection(active_out, onset_out, offset_out, channel_out,
                             high_out, low_out, True, ready, tuple(events))


class PerHandContractionDetector:
    """Emit one hand-level contraction onset while retaining per-muscle states."""

    def __init__(self, sampling_rate_hz: float, config: DetectorConfig | None = None) -> None:
        self.sampling_rate_hz = float(sampling_rate_hz)
        self.config = config or DetectorConfig()
        self.config.validate(self.sampling_rate_hz)
        self._right = _HandDetector("right", self.sampling_rate_hz, self.config)
        self._left = _HandDetector("left", self.sampling_rate_hz, self.config)
        self._sample_index = 0

    def reset(self) -> None:
        self._right.reset()
        self._left.reset()
        self._sample_index = 0

    def process(self, frame: EnvelopeFrame) -> DetectionFrame:
        n_right = len(frame.right.envelope_v2)
        n_left = len(frame.left.envelope_v2)
        if n_right != n_left:
            raise ValueError("right and left envelope blocks must contain the same number of samples")
        start = self._sample_index
        right = self._right.process(frame.right.envelope_v2, frame.right.enabled,
                                    start, self.config.enabled)
        left = self._left.process(frame.left.envelope_v2, frame.left.enabled,
                                  start, self.config.enabled)
        self._sample_index += n_right
        return DetectionFrame(right=right, left=left)
