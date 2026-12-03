"""LEGACY adapter retained for rollback only.\n\nThe active Resonance service uses live_speed_adapter.build_live_speed and\nSpeed.LiveEmgPipeline. This module still wraps the old interpreter/Bridge path\nand must not be imported by the current runtime.\n"""
from __future__ import annotations
from pathlib import Path
from typing import Any
import numpy as np
from configured_speed import ConfiguredSpeedProcessor, read_settings, new_interpreter

def build_configured_speed(settings_path: str | Path, baseline_path: str | Path) -> None:
    import resonance
    import resonance.db as db
    import resonance.si as si
    from resonance.internal import Processor
    settings = read_settings(settings_path)
    baseline = Path(baseline_path)
    new_interpreter(settings, baseline)
    class _ConfiguredTransform(Processor):
        def __init__(self) -> None:
            self._adapter = ConfiguredSpeedProcessor(settings, baseline)
            self._output_si: tuple[Any, Any, Any] | None = None
        def prepare(self, channels: db.Channels):
            if not isinstance(channels, db.Channels):
                raise TypeError("SPEED expects a numeric Channels stream")
            rate, count = float(channels.SI.samplingRate), int(channels.SI.channels)
            self._adapter.prepare(rate, count)
            self._output_si = (si.Channels(channels=1, samplingRate=rate),
                               si.Channels(channels=1, samplingRate=rate),
                               si.Channels(channels=2, samplingRate=rate))
            return self._output_si
        def online(self, channels: db.Channels):
            if self._output_si is None:
                raise RuntimeError("Configured SPEED is not prepared")
            strengths, debug_signal = self._adapter.process(np.asarray(channels), channels.TS)
            if strengths.ndim != 2 or strengths.shape[1] != 2:
                raise RuntimeError(f"Expected two contraction-event columns, got {strengths.shape}")
            if debug_signal.ndim != 2 or debug_signal.shape[1] != 2:
                raise RuntimeError(f"Expected two diagnostic columns, got {debug_signal.shape}")
            return (db.Channels(self._output_si[0], channels.TS, strengths[:, 0:1]),
                    db.Channels(self._output_si[1], channels.TS, strengths[:, 1:2]),
                    db.Channels(self._output_si[2], channels.TS, debug_signal))
    left, right, debug = _ConfiguredTransform().call(resonance.input(0))
    resonance.createOutput(left, "left_contraction_event")
    resonance.createOutput(right, "right_contraction_event")
    resonance.createOutput(debug, "emg_debug_signal")
