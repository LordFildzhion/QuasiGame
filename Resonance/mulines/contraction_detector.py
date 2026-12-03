from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np


@dataclass(frozen=True)
class ContractionDetectorSettings:
    calibration_seconds: float = 5.0
    signal_timeout: float = 0.3

    def validate(self, sampling_rate_hz: float) -> None:
        if not math.isfinite(sampling_rate_hz) or sampling_rate_hz <= 0:
            raise ValueError("sampling_rate_hz must be positive and finite")
        for name in ("calibration_seconds", "signal_timeout"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")


@dataclass(frozen=True)
class ContractionEvent:
    arm: str
    strength: float
    sample_index: int
    timestamp_ns: int | None
    peak_rms: float
    max_noise: float
    max_signal_value: float


@dataclass
class _ChannelState:
    calibration_samples: int = 0
    ready: bool = False
    max_noise: float = 0.0
    signal_value: float = 0.0
    max_signal_value: float = 0.0
    quiet_samples: int = 0
    last_above_ns: int | None = None
    calibration_values: list[float] = field(default_factory=list)

    def cancel_signal(self) -> None:
        self.signal_value = 0.0
        self.quiet_samples = 0
        self.last_above_ns = None


class ContractionEventDetector:

    ARMS = ("left", "right")

    def __init__(
        self,
        sampling_rate_hz: float,
        settings: ContractionDetectorSettings | None = None,
        enabled: tuple[bool, bool] = (True, True),
    ) -> None:
        self.sampling_rate_hz = float(sampling_rate_hz)
        self.settings = settings or ContractionDetectorSettings()
        self.settings.validate(self.sampling_rate_hz)
        self.enabled = tuple(bool(x) for x in enabled)
        if len(self.enabled) != 2:
            raise ValueError("enabled must contain exactly two channel flags")
        self._gap_limit_ns = 2.5e9 / self.sampling_rate_hz
        self._calibration_samples = max(1, math.ceil(self.sampling_rate_hz * self.settings.calibration_seconds))
        self._timeout_samples = max(1, math.ceil(self.sampling_rate_hz * self.settings.signal_timeout))
        self._timeout_ns = max(1, math.ceil(self.settings.signal_timeout * 1e9))
        self.reset()

    def reset(self) -> None:
        self._states = [_ChannelState(), _ChannelState()]
        self._last_timestamp_ns: int | None = None

    def _restart_calibration(self) -> None:
        self._states = [_ChannelState(max_signal_value=state.max_signal_value)
                        for state in self._states]

    @property
    def ready(self) -> tuple[bool, bool]:
        return tuple(state.ready for state in self._states)

    @property
    def max_noise(self) -> tuple[float | None, float | None]:
        return tuple(state.max_noise if state.ready else None for state in self._states)

    @property
    def max_signal_values(self) -> tuple[float, float]:
        return tuple(state.max_signal_value for state in self._states)

    def process(
        self,
        envelope_rms: np.ndarray,
        *,
        timestamps_ns: np.ndarray | None = None,
        valid_mask: np.ndarray | None = None,
    ) -> tuple[list[ContractionEvent], np.ndarray]:
        values = np.asarray(envelope_rms, dtype=np.float64)
        if values.ndim != 2 or values.shape[1] != 2:
            raise ValueError(f"Expected envelope shape [samples,2], got {values.shape}")
        count = values.shape[0]
        times = None
        if timestamps_ns is not None:
            times = np.asarray(timestamps_ns, dtype=np.int64).reshape(-1)
            if times.size != count:
                raise ValueError("timestamps_ns length does not match envelope")
        valid = np.isfinite(values) & (values >= 0)
        if valid_mask is not None:
            mask = np.asarray(valid_mask, dtype=bool)
            if mask.shape != values.shape:
                raise ValueError("valid_mask must have shape [samples,2]")
            valid &= mask

        pulses = np.zeros_like(values, dtype=np.float64)
        events: list[ContractionEvent] = []
        for row in range(count):
            stamp = int(times[row]) if times is not None else None
            if stamp is not None and self._last_timestamp_ns is not None:
                delta = stamp - self._last_timestamp_ns
                if delta <= 0:
                    continue
                if delta > self._gap_limit_ns:
                    self._restart_calibration()
            self._last_timestamp_ns = stamp
            for channel, arm in enumerate(self.ARMS):
                if not self.enabled[channel]:
                    continue
                state = self._states[channel]
                if not valid[row, channel]:
                    state.cancel_signal()
                    if not state.ready:
                        state.calibration_samples = 0
                        state.max_noise = 0.0
                        state.calibration_values.clear()
                    continue
                value = float(values[row, channel])
                if not state.ready:
                    state.calibration_values.append(value)
                    state.calibration_samples += 1
                    if state.calibration_samples >= self._calibration_samples:
                        calibration = np.asarray(state.calibration_values, dtype=np.float64)
                        baseline = float(np.median(calibration))
                        mad = float(np.median(np.abs(calibration - baseline)))
                        robust_sigma = 1.4826 * mad
                        q95 = float(np.percentile(calibration, 95.0))
                        state.max_noise = max(q95, baseline + 3.0 * robust_sigma)
                        state.calibration_values.clear()
                        state.ready = True
                    continue
                threshold = state.max_noise if state.signal_value == 0.0 else 0.75 * state.max_noise
                if value > threshold:
                    was_idle = state.signal_value == 0.0
                    state.signal_value = max(state.signal_value, value)
                    state.max_signal_value = max(state.max_signal_value, value)
                    state.quiet_samples = 0
                    state.last_above_ns = stamp
                    # Emit on contraction onset, not after the user relaxes.
                    if was_idle:
                        strength = float(np.clip(
                            value / max(2.0 * state.max_noise, np.finfo(np.float64).eps),
                            0.0, 1.0,
                        ))
                        events.append(ContractionEvent(
                            arm=arm,
                            strength=strength,
                            sample_index=row,
                            timestamp_ns=stamp,
                            peak_rms=value,
                            max_noise=state.max_noise,
                            max_signal_value=state.max_signal_value,
                        ))
                        pulses[row, channel] = strength
                    continue
                if state.signal_value == 0.0:
                    continue
                state.quiet_samples += 1
                expired = (stamp - state.last_above_ns >= self._timeout_ns
                           if stamp is not None and state.last_above_ns is not None
                           else state.quiet_samples >= self._timeout_samples)
                if expired:
                    state.cancel_signal()
        return events, pulses
