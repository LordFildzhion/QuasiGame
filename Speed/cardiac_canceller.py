from __future__ import annotations

import math

import numpy as np


class AdaptiveReferenceCanceller:
    """Symmetric two-channel NLMS canceller for components shared by independent EMG channels."""

    def __init__(
        self,
        sampling_rate_hz: float,
        *,
        filter_length_ms: float = 120.0,
        adaptation_rate: float = 0.015,
        reference_mean_seconds: float = 0.5,
    ) -> None:
        if not math.isfinite(sampling_rate_hz) or sampling_rate_hz <= 0:
            raise ValueError("sampling_rate_hz must be positive and finite")
        if not math.isfinite(filter_length_ms) or filter_length_ms <= 0:
            raise ValueError("filter_length_ms must be positive and finite")
        if not 0 < adaptation_rate <= 1:
            raise ValueError("adaptation_rate must be in (0, 1]")
        if not math.isfinite(reference_mean_seconds) or reference_mean_seconds <= 0:
            raise ValueError("reference_mean_seconds must be positive and finite")

        self.sampling_rate_hz = float(sampling_rate_hz)
        self.taps = max(4, int(round(self.sampling_rate_hz * filter_length_ms / 1000.0)))
        self.adaptation_rate = float(adaptation_rate)
        self._mean_alpha = 1.0 - math.exp(-1.0 / (self.sampling_rate_hz * reference_mean_seconds))
        self.reset()

    def reset(self) -> None:
        self._weights = np.zeros((2, self.taps), dtype=np.float64)
        self._history = np.zeros((2, self.taps), dtype=np.float64)
        self._reference_mean = np.zeros(2, dtype=np.float64)

    def process(self, target: np.ndarray, reference: np.ndarray) -> np.ndarray:
        desired = np.asarray(target, dtype=np.float64)
        refs = np.asarray(reference, dtype=np.float64)
        if desired.ndim != 2 or desired.shape[1] != 2 or refs.shape != desired.shape:
            raise ValueError("target and reference must both have shape [samples, 2]")

        cleaned = np.array(desired, copy=True)
        for index in range(desired.shape[0]):
            for channel in range(2):
                sample = desired[index, channel]
                ref = refs[index, channel]
                if not (math.isfinite(float(sample)) and math.isfinite(float(ref))):
                    self._history[channel].fill(0.0)
                    self._weights[channel].fill(0.0)
                    self._reference_mean[channel] = 0.0
                    continue

                self._reference_mean[channel] += self._mean_alpha * (
                    float(ref) - self._reference_mean[channel]
                )
                centered_reference = float(ref) - self._reference_mean[channel]
                history = self._history[channel]
                history[1:] = history[:-1]
                history[0] = centered_reference

                estimate = float(np.dot(self._weights[channel], history))
                error = float(sample) - estimate
                power = float(np.dot(history, history)) + 1e-18
                self._weights[channel] += (
                    self.adaptation_rate * error / power
                ) * history
                cleaned[index, channel] = error

        return cleaned
