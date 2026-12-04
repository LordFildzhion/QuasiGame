"""SPEED stage 0: validated input acquisition and per-hand channel routing.

This module deliberately does not filter, normalize, rectify, or detect contractions.
It only validates source blocks and routes independent flexor/extensor inputs to each hand.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Mapping

import numpy as np


@dataclass(frozen=True)
class SensorPair:
    flexor: int
    extensor: int

    def validate(self, hand: str) -> None:
        for name, channel in (("flexor", self.flexor), ("extensor", self.extensor)):
            if type(channel) is not int or channel < 0:
                raise ValueError(f"hands.{hand}.{name} must be a non-negative 1-based channel number (0 disables it)")
        if (self.flexor == 0) != (self.extensor == 0):
            raise ValueError(f"hands.{hand}: configure both sensors or set both to 0 to disable the hand")
        active = [c for c in (self.flexor, self.extensor) if c]
        if len(active) != len(set(active)):
            raise ValueError(f"hands.{hand}: flexor and extensor must use different input channels")

    @property
    def enabled(self) -> bool:
        return self.flexor > 0 and self.extensor > 0


@dataclass(frozen=True)
class InputLayout:
    sampling_rate_hz: float
    input_units: str
    right: SensorPair
    left: SensorPair

    def validate(self) -> None:
        if not math.isfinite(self.sampling_rate_hz) or self.sampling_rate_hz <= 0:
            raise ValueError("sampling_rate_hz must be finite and > 0")
        if self.input_units not in ("V", "mV", "uV"):
            raise ValueError("input_units must be V, mV or uV")
        self.right.validate("right")
        self.left.validate("left")
        active = [c for pair in (self.right, self.left) for c in (pair.flexor, pair.extensor) if c]
        if len(active) != len(set(active)):
            raise ValueError("An input channel cannot be assigned to more than one sensor")

    @property
    def unit_scale_to_volts(self) -> float:
        return {"V": 1.0, "mV": 1e-3, "uV": 1e-6}[self.input_units]

    @property
    def required_channel_count(self) -> int:
        return max(self.right.flexor, self.right.extensor, self.left.flexor, self.left.extensor)


@dataclass(frozen=True)
class HandInput:
    # Columns are always [flexor, extensor], independently acquired.
    samples_v: np.ndarray
    enabled: bool


@dataclass(frozen=True)
class InputFrame:
    timestamps_ns: np.ndarray
    right: HandInput
    left: HandInput
    sampling_rate_hz: float


class InputRouter:
    """Validate and route source blocks. Source channel numbers in config are 1-based."""

    def __init__(self, layout: InputLayout):
        layout.validate()
        self.layout = layout

    def process(self, samples: np.ndarray, timestamps_ns: np.ndarray,
                sampling_rate_hz: float | None = None) -> InputFrame:
        data = np.asarray(samples)
        timestamps = np.asarray(timestamps_ns)
        if data.ndim != 2:
            raise ValueError(f"source samples must be a 2D [samples, channels] array; got {data.shape}")
        if data.shape[0] == 0:
            raise ValueError("source block is empty")
        if data.shape[1] < self.layout.required_channel_count:
            raise ValueError(
                f"source has {data.shape[1]} channels, but configured input "
                f"requires channel {self.layout.required_channel_count} (1-based)"
            )
        if not np.issubdtype(data.dtype, np.number) or np.issubdtype(data.dtype, np.complexfloating):
            raise TypeError("source samples must be real numeric values")
        if not np.isfinite(data).all():
            raise ValueError("source block contains NaN or infinity; refusing to create artificial signal gaps")
        if timestamps.ndim != 1 or len(timestamps) != len(data):
            raise ValueError("timestamps_ns must be a 1D array with one timestamp per sample")
        if not np.issubdtype(timestamps.dtype, np.integer):
            raise TypeError("timestamps_ns must contain integer nanoseconds")
        if len(timestamps) > 1 and np.any(np.diff(timestamps) <= 0):
            raise ValueError("timestamps_ns must be strictly increasing")
        rate = self.layout.sampling_rate_hz if sampling_rate_hz is None else float(sampling_rate_hz)
        if not math.isfinite(rate) or not math.isclose(rate, self.layout.sampling_rate_hz, abs_tol=0.05, rel_tol=0):
            raise ValueError(
                f"source sampling rate {rate:g} Hz does not match configured "
                f"{self.layout.sampling_rate_hz:g} Hz"
            )

        volts = np.asarray(data, dtype=np.float64) * self.layout.unit_scale_to_volts

        def route(pair: SensorPair) -> HandInput:
            if not pair.enabled:
                return HandInput(np.zeros((len(data), 2), dtype=np.float64), False)
            return HandInput(
                np.column_stack((volts[:, pair.flexor - 1], volts[:, pair.extensor - 1])),
                True,
            )

        return InputFrame(
            timestamps_ns=timestamps.copy(),
            right=route(self.layout.right),
            left=route(self.layout.left),
            sampling_rate_hz=rate,
        )


def layout_from_dict(config: Mapping[str, object]) -> InputLayout:
    source = config.get("source")
    hands = config.get("hands")
    if not isinstance(source, Mapping) or not isinstance(hands, Mapping):
        raise ValueError("pipeline config requires source and hands objects")

    def pair(name: str) -> SensorPair:
        hand = hands.get(name)
        if not isinstance(hand, Mapping):
            raise ValueError(f"hands.{name} must be an object")
        return SensorPair(flexor=hand.get("flexor", 0), extensor=hand.get("extensor", 0))

    rate = source.get("sampling_rate_hz")
    units = source.get("input_units")
    if type(rate) not in (int, float) or not isinstance(units, str):
        raise ValueError("source.sampling_rate_hz must be numeric and source.input_units a string")
    layout = InputLayout(float(rate), units, pair("right"), pair("left"))
    layout.validate()
    return layout
