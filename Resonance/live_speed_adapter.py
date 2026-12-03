"""Resonance adapter for the independent Speed.LiveEmgPipeline.

Resonance owns acquisition and LSL. This adapter only receives Resonance channel
blocks, calls the processing pipeline, and republishes intermediate stages as
ordinary Resonance output streams for the existing viewers.
"""
from __future__ import annotations

import configparser
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from Speed.live_pipeline import LiveEmgPipeline


PREVIEW_OUTPUTS = {
    "raw": "SPEED_pipeline_raw",
    "common_mode": "SPEED_pipeline_common_mode",
    "filtered": "SPEED_pipeline_filtered",
    "tkeo": "SPEED_pipeline_tkeo",
    "rectified": "SPEED_pipeline_rectified",
    "envelope": "SPEED_pipeline_envelope",
    "detector": "SPEED_pipeline_detector",
    "threshold_high": "SPEED_pipeline_threshold_high",
    "threshold_low": "SPEED_pipeline_threshold_low",
    "hand_active": "SPEED_pipeline_hand_active",
}


def _read_config(config_path: Path, settings_path: Path, sampling_rate_hz: float):
    with config_path.open("r", encoding="utf-8-sig") as file:
        config: dict[str, Any] = json.load(file)

    # The connected Resonance stream is authoritative. The JSON value is only
    # a default for offline tests and must not make 500 Hz replay the only mode.
    config.setdefault("source", {})["sampling_rate_hz"] = float(sampling_rate_hz)

    settings = configparser.ConfigParser()
    if settings_path.is_file():
        settings.read(settings_path, encoding="utf-8")
    values = settings["pipeline"] if settings.has_section("pipeline") else {}

    def get_int(key: str, default: int) -> int:
        raw = float(values.get(key, default))
        if not math.isfinite(raw) or not raw.is_integer():
            raise ValueError(f"Setting {key} must be a finite integer")
        return int(raw)

    def get_float(key: str, default: float) -> float:
        return float(values.get(key, default))

    def get_bool(key: str, default: bool) -> bool:
        value = values.get(key)
        if value is None:
            return default
        normalized = value.strip().lower()
        if normalized in ("1", "true", "yes", "on"):
            return True
        if normalized in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"Invalid boolean setting {key}={value!r}")

    source = config.setdefault("source", {})
    source["input_units"] = values.get("input_units", source.get("input_units", "V"))

    hands = config.setdefault("hands", {})
    for hand in ("right", "left"):
        pair = hands.setdefault(hand, {})
        pair["flexor"] = get_int(f"{hand}_flexor", int(pair.get("flexor", 0)))
        pair["extensor"] = get_int(f"{hand}_extensor", int(pair.get("extensor", 0)))

    stages = config.setdefault("stages", {})
    # Stage 1 is deliberately not available for activation yet. It remains a
    # pass-through until a new implementation is independently validated.
    stages.setdefault("common_mode", {})["enabled"] = False

    filtering = stages.setdefault("filtering", {})
    filtering.update({
        "enabled": get_bool("filtering_enabled", bool(filtering.get("enabled", True))),
        "low_hz": get_float("filter_low_hz", float(filtering.get("low_hz", 20.0))),
        "high_hz": get_float("filter_high_hz", float(filtering.get("high_hz", 200.0))),
        "notch_hz": get_float("notch_hz", float(filtering.get("notch_hz", 50.0))),
        "notch_q": get_float("notch_q", float(filtering.get("notch_q", 30.0))),
        "order": get_int("filter_order", int(filtering.get("order", 4))),
    })

    tkeo = stages.setdefault("tkeo", {})
    tkeo["enabled"] = get_bool("tkeo_enabled", bool(tkeo.get("enabled", True)))

    envelope = stages.setdefault("envelope", {})
    envelope.update({
        "enabled": get_bool("envelope_enabled", bool(envelope.get("enabled", True))),
        "cutoff_hz": get_float("envelope_cutoff_hz", float(envelope.get("cutoff_hz", 5.0))),
        "order": get_int("envelope_order", int(envelope.get("order", 2))),
        "rectification": values.get("rectification", envelope.get("rectification", "positive")),
    })

    detector = stages.setdefault("contraction_detector", {})
    detector.update({
        "enabled": get_bool("detector_enabled", bool(detector.get("enabled", True))),
        "baseline_seconds": get_float("baseline_seconds", float(detector.get("baseline_seconds", 1.0))),
        "onset_sigma": get_float("onset_sigma", float(detector.get("onset_sigma", 4.0))),
        "offset_sigma": get_float("offset_sigma", float(detector.get("offset_sigma", 2.0))),
        "min_threshold_v2": get_float("min_threshold_v2", float(detector.get("min_threshold_v2", 1e-12))),
        "min_on_ms": get_float("min_on_ms", float(detector.get("min_on_ms", 25.0))),
        "min_off_ms": get_float("min_off_ms", float(detector.get("min_off_ms", 60.0))),
        "refractory_ms": get_float("refractory_ms", float(detector.get("refractory_ms", 100.0))),
    })

    recalibration_counter = get_int("recalibrate_counter", 0)
    return config, recalibration_counter


class _LivePipelineTransform:
    """Small state holder separated from Resonance's Processor wrapper."""

    def __init__(self, config_path: Path, settings_path: Path, sampling_rate_hz: float):
        self.config_path = config_path
        self.settings_path = settings_path
        self.sampling_rate_hz = float(sampling_rate_hz)
        # Start with the checked-in JSON defaults first. If the UI settings
        # file is malformed at startup, keep this known-good pipeline alive.
        base_config, _ = _read_config(
            self.config_path, Path("__speed_missing_settings__.ini"), self.sampling_rate_hz
        )
        self.pipeline: LiveEmgPipeline | None = LiveEmgPipeline(base_config)
        self.config_signature = json.dumps(
            base_config, sort_keys=True, separators=(",", ":")
        )
        self.settings_mtime_ns: int | None = None
        self.recalibration_counter = 0
        self.reload(force=True)

    def reload(self, force: bool = False) -> None:
        try:
            stat = self.settings_path.stat() if self.settings_path.is_file() else None
            mtime_ns = stat.st_mtime_ns if stat else None
            if not force and mtime_ns == self.settings_mtime_ns:
                return

            config, recalibration_counter = _read_config(
                self.config_path, self.settings_path, self.sampling_rate_hz
            )
            signature = json.dumps(config, sort_keys=True, separators=(",", ":"))

            if self.pipeline is None or signature != self.config_signature:
                candidate = LiveEmgPipeline(config)
                self.pipeline = candidate
                self.config_signature = signature
                print("SPEED: live EMG pipeline settings applied; stage state reset", flush=True)
            elif recalibration_counter != self.recalibration_counter:
                self.pipeline.recalibrate()
                print("SPEED: detector quiet-baseline recalibration requested", flush=True)

            self.recalibration_counter = recalibration_counter
            self.settings_mtime_ns = mtime_ns
        except Exception as exc:
            # A malformed edit must not terminate the acquisition service or replace
            # the last known-good processing configuration.
            self.settings_mtime_ns = (
                self.settings_path.stat().st_mtime_ns
                if self.settings_path.is_file() else None
            )
            print(f"SPEED: pipeline settings rejected; keeping previous settings: {exc}", flush=True)

    def process(self, channels):
        self.reload()
        if self.pipeline is None:
            raise RuntimeError("SPEED live pipeline was not initialized")

        frame = self.pipeline.process(
            np.asarray(channels),
            np.asarray(channels.TS, dtype=np.int64),
            sampling_rate_hz=self.sampling_rate_hz,
        )
        output: dict[str, np.ndarray] = {}

        for key in ("raw", "common_mode", "filtered", "tkeo", "rectified",
                    "envelope", "detector", "threshold_high", "threshold_low"):
            output[key] = np.column_stack((frame.right[key], frame.left[key]))

        output["hand_active"] = np.column_stack((
            frame.right["hand_active"], frame.left["hand_active"]
        ))
        return output


def build_live_speed(config_path: str | Path, settings_path: str | Path) -> None:
    """Attach the new pipeline to Resonance's existing input and output graph."""
    import resonance
    import resonance.db as db
    import resonance.si as si
    from resonance.internal import Processor

    config_file = Path(config_path)
    settings_file = Path(settings_path)

    class _ResonanceLiveTransform(Processor):
        def __init__(self) -> None:
            self._runtime: _LivePipelineTransform | None = None
            self._output_sis: dict[str, Any] = {}

        def prepare(self, channels: db.Channels):
            if not isinstance(channels, db.Channels):
                raise TypeError("SPEED expects a numeric Resonance Channels stream")

            rate = float(channels.SI.samplingRate)
            self._runtime = _LivePipelineTransform(config_file, settings_file, rate)

            for key in PREVIEW_OUTPUTS:
                channel_count = 2 if key == "hand_active" else 4
                self._output_sis[key] = si.Channels(
                    channels=channel_count,
                    samplingRate=rate,
                )
            return tuple(self._output_sis.values())

        def online(self, channels: db.Channels):
            if self._runtime is None:
                raise RuntimeError("SPEED live pipeline is not prepared")

            values = self._runtime.process(channels)
            return tuple(
                db.Channels(self._output_sis[key], channels.TS, values[key])
                for key in PREVIEW_OUTPUTS
            )

    streams = _ResonanceLiveTransform().call(resonance.input(0))
    for key, stream in zip(PREVIEW_OUTPUTS, streams):
        resonance.createOutput(stream, PREVIEW_OUTPUTS[key])
