"""Resonance adapter for the independent Speed.LiveEmgPipeline.

Resonance owns acquisition and LSL. This adapter only receives Resonance channel
blocks, calls the processing pipeline, and publishes one stable Resonance output.
The GUI chooses which intermediate stage is carried by that output.
"""
from __future__ import annotations

import configparser
import hashlib
import json
import math
import traceback
from pathlib import Path
from typing import Any

import numpy as np

from Speed.live_pipeline import LiveEmgPipeline
from Bridge.emg_game_bridge import GameBridgePublisher


OUTPUT_NAME = "SPEED_signal"
OUTPUT_STAGES = {
    "raw", "common_mode", "filtered", "tkeo",
    "rectified", "envelope", "detector", "hand_strength",
}


def _read_config(config_path: Path, settings_path: Path, sampling_rate_hz: float,
                 settings_text: str | None = None):
    with config_path.open("r", encoding="utf-8-sig") as file:
        config: dict[str, Any] = json.load(file)

    # The connected Resonance stream is authoritative. The JSON value is only
    # a default for offline tests and must not make 500 Hz replay the only mode.
    config.setdefault("source", {})["sampling_rate_hz"] = float(sampling_rate_hz)

    settings = configparser.ConfigParser(interpolation=None)
    if settings_text is not None:
        settings.read_string(settings_text)
    elif settings_path.is_file():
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
    common_mode = stages.setdefault("common_mode", {})
    common_mode.update({
        "enabled": get_bool("common_mode_enabled", bool(common_mode.get("enabled", False))),
        "algorithm": values.get("common_mode_algorithm", common_mode.get("algorithm", "car")).strip().lower(),
        "car_strength": get_float("common_mode_car_strength", float(common_mode.get("car_strength", 0.5))),
        "filter_length_ms": get_float("common_mode_filter_length_ms", float(common_mode.get("filter_length_ms", 120.0))),
        "adaptation_rate": get_float("common_mode_adaptation_rate", float(common_mode.get("adaptation_rate", 0.015))),
        "reference_mean_seconds": get_float("common_mode_reference_mean_seconds", float(common_mode.get("reference_mean_seconds", 0.5))),
    })

    if common_mode["algorithm"] not in ("car", "nlms"):
        raise ValueError("common_mode_algorithm must be 'car' or 'nlms'")
    if not 0.0 <= common_mode["car_strength"] <= 1.0:
        raise ValueError("common_mode_car_strength must be between 0 and 1")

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

    output_stage = values.get("output_stage", "envelope").strip()
    if output_stage not in OUTPUT_STAGES:
        raise ValueError(f"Invalid SPEED output_stage={output_stage!r}")
    config["_output_stage"] = output_stage

    config["_game_calibration_repetitions"] = get_int("game_calibration_repetitions", 3)
    if config["_game_calibration_repetitions"] < 1:
        raise ValueError("game_calibration_repetitions must be positive")
    recalibration_counter = get_int("recalibrate_counter", 0)
    game_calibration_counter = get_int("game_recalibrate_counter", 0)
    return config, recalibration_counter, game_calibration_counter


class _LivePipelineTransform:
    """Small state holder separated from Resonance's Processor wrapper."""

    def __init__(self, config_path: Path, settings_path: Path, sampling_rate_hz: float):
        self.config_path = config_path
        self.settings_path = settings_path
        self.sampling_rate_hz = float(sampling_rate_hz)
        # Start with the checked-in JSON defaults first. If the UI settings
        # file is malformed at startup, keep this known-good pipeline alive.
        base_config, _, _ = _read_config(
            self.config_path, Path("__speed_missing_settings__.ini"), self.sampling_rate_hz
        )
        self.output_stage = base_config.pop("_output_stage", "envelope")
        self.pipeline: LiveEmgPipeline | None = LiveEmgPipeline(base_config)
        self.config_signature = json.dumps(
            base_config, sort_keys=True, separators=(",", ":")
        )
        self.settings_fingerprint: str | None = None
        self.failed_settings_fingerprint: str | None = None
        self.recalibration_counter = 0
        self.game_calibration_counter = 0
        self.publisher = GameBridgePublisher()
        self._calibration_logged: set[str] = set()
        self._input_diagnostic_printed = False
        self.reload(force=True)

    def reload(self, force: bool = False) -> None:
        try:
            raw_settings = self.settings_path.read_bytes() if self.settings_path.is_file() else b""
            fingerprint = hashlib.sha256(raw_settings).hexdigest() if raw_settings else None
            if not force and fingerprint == self.settings_fingerprint:
                return

            settings_text = raw_settings.decode("utf-8-sig") if raw_settings else None
            config, recalibration_counter, game_calibration_counter = _read_config(
                self.config_path, self.settings_path, self.sampling_rate_hz,
                settings_text=settings_text,
            )
            self.output_stage = config.pop("_output_stage", "envelope")
            signature = json.dumps(config, sort_keys=True, separators=(",", ":"))

            changed = self.pipeline is None or signature != self.config_signature
            recalibration_requested = (
                not changed and recalibration_counter != self.recalibration_counter
            )
            game_recalibration_requested = (
                not changed and game_calibration_counter != self.game_calibration_counter
            )
            if changed:
                candidate = LiveEmgPipeline(config)
                self.pipeline = candidate
                self.config_signature = signature
                self._calibration_logged.clear()
            else:
                if recalibration_requested:
                    self.pipeline.recalibrate()
                if game_recalibration_requested:
                    self.pipeline.recalibrate_game()

            self.recalibration_counter = recalibration_counter
            self.game_calibration_counter = game_calibration_counter
            self.settings_fingerprint = fingerprint
            self.failed_settings_fingerprint = None

            hands = config.get("hands", {})
            right = hands.get("right", {})
            left = hands.get("left", {})
            print(
                "SPEED: settings loaded from "
                f"{self.settings_path}; right flexor/extensor="
                f"{right.get('flexor')}/{right.get('extensor')}, left="
                f"{left.get('flexor')}/{left.get('extensor')}, "
                f"output_stage={self.output_stage}; "
                f"pipeline={'rebuilt' if changed else 'kept'}",
                flush=True,
            )
            if recalibration_requested:
                print("SPEED: detector quiet-baseline recalibration requested", flush=True)
            if game_recalibration_requested:
                self._calibration_logged.clear()
                print("SPEED: game strength calibration restarted; perform 3 strong contractions per enabled hand", flush=True)
        except Exception as exc:
            # Keep the last known-good pipeline. Do not mark a malformed or
            # partially-written file as applied: retry it on the next data block.
            try:
                raw_settings = self.settings_path.read_bytes() if self.settings_path.is_file() else b""
                fingerprint = hashlib.sha256(raw_settings).hexdigest() if raw_settings else None
            except OSError:
                fingerprint = None
            if fingerprint != self.failed_settings_fingerprint:
                print(
                    f"SPEED: settings rejected; keeping previous settings "
                    f"(file: {self.settings_path}): {exc}",
                    flush=True,
                )
                self.failed_settings_fingerprint = fingerprint

    def process(self, channels):
        self.reload()
        if self.pipeline is None:
            raise RuntimeError("SPEED live pipeline was not initialized")

        source_data = np.asarray(channels)
        if not self._input_diagnostic_printed:
            print(
                f"SPEED: Resonance input shape={source_data.shape}, dtype={source_data.dtype}; "
                "channel numbers in the panel are 1-based source columns",
                flush=True,
            )
            self._input_diagnostic_printed = True

        frame = self.pipeline.process(
            source_data,
            np.asarray(channels.TS, dtype=np.int64),
            sampling_rate_hz=self.sampling_rate_hz,
        )
        if frame.game_events:
            try:
                sent = self.publisher.publish_events(frame.game_events)
                if sent:
                    print(f"SPEED: sent {sent} calibrated contraction event(s) to QuasiGame", flush=True)
            except OSError as exc:
                print(f"SPEED: UDP game bridge send failed: {exc}", flush=True)

        for hand, progress in frame.game_calibration.items():
            count, total, reference = progress
            if reference is not None and hand not in self._calibration_logged:
                print(f"SPEED: {hand} game strength calibrated from {total} contractions; reference={reference:.6g} V^2", flush=True)
                self._calibration_logged.add(hand)

        stage = self.output_stage
        if stage not in OUTPUT_STAGES:
            stage = "envelope"
        # One stable Resonance stream carries the currently selected stage.
        # Channel order is right flexor/extensor, then left flexor/extensor. For hand_strength, each hand's scalar strength is duplicated into its two slots.
        return np.column_stack((frame.right[stage], frame.left[stage]))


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
            self._output_si: Any | None = None

        def prepare(self, channels: db.Channels):
            print("SPEED: prepare started", flush=True)
            try:
                if not isinstance(channels, db.Channels):
                    raise TypeError(
                        f"SPEED expects a numeric Resonance Channels stream, got {type(channels)!r}"
                    )

                print(
                    "SPEED: prepare input metadata: "
                    f"SI={channels.SI!r}, "
                    f"samplingRate={getattr(channels.SI, 'samplingRate', '<missing>')!r}, "
                    f"channels={getattr(channels.SI, 'channels', '<missing>')!r}",
                    flush=True,
                )
                rate = float(channels.SI.samplingRate)
                if not math.isfinite(rate) or rate <= 0:
                    raise ValueError(f"Invalid Resonance sampling rate: {rate!r}")

                print(f"SPEED: initializing pipeline at {rate:g} Hz", flush=True)
                self._runtime = _LivePipelineTransform(config_file, settings_file, rate)

                print("SPEED: creating 4-channel output metadata", flush=True)
                self._output_si = si.Channels(channels=4, samplingRate=rate)
                print("SPEED: prepare completed", flush=True)
                return (self._output_si,)
            except Exception:
                print("SPEED: exception inside prepare:", flush=True)
                traceback.print_exc()
                raise

        def online(self, channels: db.Channels):
            if self._runtime is None:
                raise RuntimeError("SPEED live pipeline is not prepared")

            if self._output_si is None:
                raise RuntimeError("SPEED output stream is not prepared")
            values = self._runtime.process(channels)
            return (db.Channels(self._output_si, channels.TS, values),)

    try:
        print("SPEED: connecting Resonance input(0)", flush=True)
        source = resonance.input(0)
        print(f"SPEED: input(0) resolved: {source!r}", flush=True)
        (stream,) = _ResonanceLiveTransform().call(source)
        print("SPEED: processor call completed; registering output", flush=True)
        resonance.createOutput(stream, OUTPUT_NAME)
        print(f"SPEED: output {OUTPUT_NAME!r} registered", flush=True)
    except Exception:
        print("SPEED: exception while attaching processor:", flush=True)
        traceback.print_exc()
        raise
