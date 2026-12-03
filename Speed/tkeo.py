from __future__ import annotations

import numpy as np


class StreamingTKEO:
    """Causal, chunk-invariant Teager–Kaiser energy operator for multichannel data.

    The operator uses psi[x[n-1]] = x[n-1]**2 - x[n-2] * x[n].
    Its output is delayed by one sample, which avoids looking into the future.
    Negative values are clipped to zero because the downstream EMG envelope
    represents non-negative activity energy.
    """

    def __init__(self, channels: int = 2) -> None:
        if type(channels) is not int or channels < 1:
            raise ValueError("channels must be a positive integer")
        self.channels = channels
        self.reset()

    def reset(self) -> None:
        self._previous: np.ndarray | None = None
        self._previous_previous: np.ndarray | None = None

    def process(self, samples: np.ndarray) -> np.ndarray:
        values = np.asarray(samples, dtype=np.float64)
        if values.ndim != 2 or values.shape[1] != self.channels:
            raise ValueError(
                f"Expected [samples, {self.channels}], got {values.shape}"
            )
        if not np.isfinite(values).all():
            raise ValueError("StreamingTKEO accepts finite contiguous samples only")

        output = np.zeros_like(values)
        for index, current in enumerate(values):
            if self._previous is not None and self._previous_previous is not None:
                energy = self._previous * self._previous - self._previous_previous * current
                output[index] = np.maximum(energy, 0.0)
            self._previous_previous = (
                None if self._previous is None else self._previous.copy()
            )
            self._previous = current.copy()
        return output
