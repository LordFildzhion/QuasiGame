"""Stage 2: clean causal EMG band-pass and optional mains notch filtering.

This module is intentionally independent from the legacy SPEED signal-processing
implementation. It consumes one [samples, 2] pair per hand in [flexor, extensor]
order and keeps filter state between consecutive blocks.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from scipy.signal import butter, iirnotch, sosfilt, sosfilt_zi, tf2sos


@dataclass(frozen=True)
class FilterConfig:
    low_hz: float = 20.0
    high_hz: float = 200.0
    notch_hz: float = 50.0
    notch_q: float = 30.0
    order: int = 4
    enabled: bool = True

    def validate(self, sampling_rate_hz: float) -> None:
        nyquist = sampling_rate_hz / 2.0
        if not math.isfinite(sampling_rate_hz) or sampling_rate_hz <= 0:
            raise ValueError("sampling_rate_hz must be finite and positive")
        if not (math.isfinite(self.low_hz) and math.isfinite(self.high_hz)
                and 0 < self.low_hz < self.high_hz < nyquist):
            raise ValueError("filter edges must satisfy 0 < low_hz < high_hz < Nyquist")
        if type(self.order) is not int or self.order < 1 or self.order > 10:
            raise ValueError("filter order must be an integer from 1 to 10")
        if not math.isfinite(self.notch_q) or self.notch_q <= 0:
            raise ValueError("notch_q must be finite and positive")
        if not math.isfinite(self.notch_hz) or self.notch_hz < 0:
            raise ValueError("notch_hz must be 0 (disabled) or a positive frequency")
        if self.notch_hz != 0 and self.notch_hz >= nyquist:
            raise ValueError("notch_hz must be below Nyquist")


@dataclass(frozen=True)
class HandFilteredSignal:
    raw_v: np.ndarray
    filtered_v: np.ndarray
    enabled: bool
    filtering_applied: bool


@dataclass(frozen=True)
class FilteredFrame:
    right: HandFilteredSignal
    left: HandFilteredSignal


class _TwoChannelFilter:
    """Two independent causal filter states, one for each sensor channel."""

    def __init__(self, sampling_rate_hz: float, config: FilterConfig) -> None:
        self.fs = float(sampling_rate_hz)
        self.config = config
        config.validate(self.fs)
        self.band_sos = butter(
            config.order, [config.low_hz, config.high_hz],
            btype="bandpass", fs=self.fs, output="sos",
        )
        self.notch_sos = None
        if config.notch_hz > 0:
            b, a = iirnotch(config.notch_hz, config.notch_q, fs=self.fs)
            self.notch_sos = tf2sos(b, a)
        self.reset()

    def reset(self) -> None:
        self._band_zi: list[np.ndarray | None] = [None, None]
        self._notch_zi: list[np.ndarray | None] = [None, None]

    @staticmethod
    def _validate_pair(samples: np.ndarray) -> np.ndarray:
        data = np.asarray(samples, dtype=np.float64)
        if data.ndim != 2 or data.shape[1] != 2:
            raise ValueError("hand samples must have shape [samples, 2] in [flexor, extensor] order")
        if data.shape[0] == 0:
            raise ValueError("hand sample block must not be empty")
        if not np.isfinite(data).all():
            raise ValueError("hand samples must contain only finite values")
        return data

    def process(self, samples: np.ndarray) -> np.ndarray:
        data = self._validate_pair(samples)
        if not self.config.enabled:
            return data.copy()

        output = np.empty_like(data)
        for channel in range(2):
            x = data[:, channel]
            band_zi = self._band_zi[channel]
            if band_zi is None:
                band_zi = sosfilt_zi(self.band_sos) * x[0]
            band, self._band_zi[channel] = sosfilt(self.band_sos, x, zi=band_zi)

            if self.notch_sos is not None:
                notch_zi = self._notch_zi[channel]
                if notch_zi is None:
                    notch_zi = sosfilt_zi(self.notch_sos) * band[0]
                band, self._notch_zi[channel] = sosfilt(self.notch_sos, band, zi=notch_zi)
            output[:, channel] = band
        return output


class PerHandFilteringStage:
    """Filter right and left hands with fully independent channel state."""

    def __init__(self, sampling_rate_hz: float, config: FilterConfig | None = None) -> None:
        self.sampling_rate_hz = float(sampling_rate_hz)
        self.config = config or FilterConfig()
        self.config.validate(self.sampling_rate_hz)
        self._right = _TwoChannelFilter(self.sampling_rate_hz, self.config)
        self._left = _TwoChannelFilter(self.sampling_rate_hz, self.config)

    def reset(self) -> None:
        self._right.reset()
        self._left.reset()

    def process(self, right_samples: np.ndarray, left_samples: np.ndarray | None = None) -> FilteredFrame:
        right = _TwoChannelFilter._validate_pair(right_samples)
        if left_samples is None:
            left = np.zeros_like(right)
            left_enabled = False
        else:
            left = _TwoChannelFilter._validate_pair(left_samples)
            if len(left) != len(right):
                raise ValueError("right and left blocks must contain the same number of samples")
            left_enabled = True

        right_filtered = self._right.process(right)
        left_filtered = self._left.process(left) if left_enabled else np.zeros_like(left)
        return FilteredFrame(
            right=HandFilteredSignal(right.copy(), right_filtered, True, self.config.enabled),
            left=HandFilteredSignal(left.copy(), left_filtered, left_enabled,
                                    self.config.enabled and left_enabled),
        )
