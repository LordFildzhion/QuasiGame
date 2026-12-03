from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from adaptive_normalizer import (
    AdaptiveEMGInterpreter,
    ChannelQualityProfile,
    RollingNormalizerConfig,
    load_baseline_report,
)
from emg_interpreter import FilterConfig
from final_emg_interpreter import FinalEMGInterpreter
from noise_quality import MainsCancellerConfig, SignalQualityConfig, NoiseSuppressor, SignalQualityMonitor
from contraction_detector import ContractionDetectorSettings, ContractionEventDetector
from cardiac_canceller import AdaptiveReferenceCanceller


@dataclass(frozen=True)
class SpeedSettings:

    source_service: str

    source_stream: str


    sampling_rate_hz: float


    input_units: str


    left_channel: int

    right_channel: int

    left_sensor_name: str

    right_sensor_name: str



    threshold_mode: str


    low_hz: float


    high_hz: float


    notch_hz: float

    notch_q: float


    filter_order: int


    rms_window_ms: float

    attack_ms: float


    release_ms: float


    rolling_window_seconds: float


    bridge_enabled: bool

    bridge_host: str

    bridge_port: int

    event_detector: ContractionDetectorSettings
    left_wrist_channel: int = 0
    right_wrist_channel: int = 0
    cardiac_cancellation_enabled: bool = False
    tkeo_enabled: bool = False
    display_mode: str = "pulses"

    @property
    def source_indices(self) -> tuple[int | None, int | None]:

        return (self.left_channel - 1 if self.left_channel else None,
                self.right_channel - 1 if self.right_channel else None)

    @property
    def unit_scale(self) -> float:

        return {"V": 1.0, "mV": 1e-3, "uV": 1e-6}[self.input_units]


def _read_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"SPEED settings file not found: {path}")
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate SPEED settings key: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"Invalid JSON constant in SPEED settings: {value}")

    with path.open(encoding="utf-8-sig") as file:
        cfg = json.load(file, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    if not isinstance(cfg, dict):
        raise ValueError("SPEED settings must be a JSON object")
    for section in ("source", "channels", "filter", "normalization"):
        if section not in cfg:
            raise ValueError(f"Missing {section} object in {path}")
    if not ("bridge" in cfg or "game" in cfg):
        raise ValueError(f"Missing bridge object in {path}")
    for section in ("source", "channels", "filter", "normalization", "bridge", "game", "event_detection", "diagnostics", "artifact_cancellation"):
        if section in cfg and not isinstance(cfg[section], dict):
            raise ValueError(f"{section} must be a JSON object in {path}")
    return cfg


def read_settings(path: str | Path) -> SpeedSettings:
    cfg = _read_config(path)
    missing = object()

    def get(section: str, key: str, default: Any = missing):
        value = cfg.get(section, {}).get(key, default)
        if value is missing:
            raise ValueError(f"Missing SPEED setting: {section}.{key}")
        return value

    def txt(section: str, key: str, default: Any = missing) -> str:
        value = get(section, key, default)
        if not isinstance(value, str):
            raise ValueError(f"{section}.{key} must be a JSON string")
        return value.strip()

    def num(section: str, key: str, default: Any = missing) -> float:
        value = get(section, key, default)
        if type(value) not in (int, float):
            raise ValueError(f"{section}.{key} must be a JSON number")
        try:
            n = float(value)
        except OverflowError as exc:
            raise ValueError(f"{section}.{key} must be finite") from exc
        if not math.isfinite(n):
            raise ValueError(f"{section}.{key} must be finite")
        return n

    def integer(section: str, key: str, default: Any = missing) -> int:
        value = get(section, key, default)
        if type(value) is not int:
            raise ValueError(f"{section}.{key} must be a JSON integer")
        return value

    def boolean(section: str, key: str) -> bool:
        value = get(section, key)
        if type(value) is not bool:
            raise ValueError(f"{section}.{key} must be a JSON boolean")
        return value

    bridge_section = "bridge" if "bridge" in cfg else "game"
    legacy = cfg.get("game", {})
    value = SpeedSettings(
        source_service=txt("source", "service"),
        source_stream=txt("source", "stream"),
        sampling_rate_hz=num("source", "sampling_rate_hz"),
        input_units=txt("source", "input_units"),
        left_channel=integer("channels", "left_channel"),
        right_channel=integer("channels", "right_channel"),
        left_sensor_name=txt("channels", "left_sensor_name"),
        right_sensor_name=txt("channels", "right_sensor_name"),
        threshold_mode=txt("normalization", "threshold_mode").lower(),
        low_hz=num("filter", "low_hz"),
        high_hz=num("filter", "high_hz"),
        notch_hz=num("filter", "notch_hz"),
        notch_q=num("filter", "notch_q"),
        filter_order=integer("filter", "order"),
        rms_window_ms=num("filter", "rms_window_ms"),
        attack_ms=num("filter", "attack_ms"),
        release_ms=num("filter", "release_ms"),
        rolling_window_seconds=num("normalization", "rolling_window_seconds"),
        bridge_enabled=boolean(bridge_section, "enabled" if bridge_section == "bridge" else "udp_enabled"),
        bridge_host=txt(bridge_section, "host" if bridge_section == "bridge" else "udp_host", legacy.get("udp_host", "127.0.0.1")),
        bridge_port=integer(bridge_section, "port" if bridge_section == "bridge" else "udp_port", legacy.get("udp_port", 8765)),
        left_wrist_channel=integer("channels", "left_wrist_channel", 0),
        right_wrist_channel=integer("channels", "right_wrist_channel", 0),
        cardiac_cancellation_enabled=(boolean("artifact_cancellation", "cardiac_enabled")
                                      if "cardiac_enabled" in cfg.get("artifact_cancellation", {}) else False),
        tkeo_enabled=boolean("filter", "tkeo_enabled") if "tkeo_enabled" in cfg.get("filter", {}) else False,
        display_mode=txt("diagnostics", "default_output", "pulses"),
        event_detector=ContractionDetectorSettings(
            calibration_seconds=num("event_detection", "calibration_seconds", 5.0),
            signal_timeout=num("event_detection", "signal_timeout", 0.3),
        ),
    )
    validate_settings(value)
    return value


def validate_settings(settings: SpeedSettings) -> None:
    s = settings
    if not s.source_service or not s.source_stream:
        raise ValueError("source.service and source.stream cannot be blank")
    if any(ch in s.source_service + s.source_stream for ch in "&=?\r\n"):
        raise ValueError("source service and stream names cannot contain &, =, ?, or newlines")
    if s.input_units not in ("V", "mV", "uV"):
        raise ValueError("source.input_units must be V, mV or uV")
    if s.sampling_rate_hz <= 0:
        raise ValueError("source.sampling_rate_hz must be > 0")
    if not s.left_sensor_name or not s.right_sensor_name:
        raise ValueError("Channel sensor_name labels cannot be empty")
    if s.left_channel < 0 or s.right_channel < 0:
        raise ValueError("Channel numbers must be positive, or zero when disabled")
    if s.left_channel == 0 and s.right_channel == 0:
        raise ValueError("At least one signal channel must be enabled")
    if s.left_channel != 0 and s.left_channel == s.right_channel:
        raise ValueError("left_channel and right_channel must differ, unless disabled")
    if s.cardiac_cancellation_enabled:
        missing_wrist = [side for side, finger, wrist in (
            ("left", s.left_channel, s.left_wrist_channel),
            ("right", s.right_channel, s.right_wrist_channel),
        ) if finger and not wrist]
        if missing_wrist:
            raise ValueError("Cardiac artifact cancellation requires a wrist reference channel for: "
                             + ", ".join(missing_wrist))
    for name, channel in (("left_wrist_channel", s.left_wrist_channel), ("right_wrist_channel", s.right_wrist_channel)):
        if channel < 0:
            raise ValueError(f"channels.{name} must be positive or zero when disabled")
    active_channels = [channel for channel in (
        s.left_channel, s.right_channel, s.left_wrist_channel, s.right_wrist_channel
    ) if channel]
    if len(active_channels) != len(set(active_channels)):
        raise ValueError("Finger and wrist sensor channels must be distinct")
    if s.display_mode not in ("pulses", "filtered", "tkeo", "envelope", "cardiac_cancelled"):
        raise ValueError("diagnostics.default_output must be pulses, filtered, tkeo, envelope or cardiac_cancelled")
    if s.threshold_mode not in ("baseline", "manual"):
        raise ValueError("normalization.threshold_mode must be baseline or manual")
    if s.rolling_window_seconds <= 0:
        raise ValueError("normalization.rolling_window_seconds must be > 0")
    if not 1 <= s.bridge_port <= 65535:
        raise ValueError("bridge.port must be in [1, 65535]")
    if not s.bridge_host:
        raise ValueError("bridge.host cannot be empty")
    filters = make_filter(s)
    filters.validate(s.sampling_rate_hz)

    if s.sampling_rate_hz <= 110:
        raise ValueError("This EMG pipeline requires sampling_rate_hz > 110 (50Hz quality bands)")
    make_rolling(s).validate(s.sampling_rate_hz)
    s.event_detector.validate(s.sampling_rate_hz)


def make_filter(s: SpeedSettings) -> FilterConfig:
    return FilterConfig(
        low_hz=s.low_hz,
        high_hz=s.high_hz,
        notch_hz=s.notch_hz if s.notch_hz > 0 else None,
        notch_q=s.notch_q,
        order=s.filter_order,
        rms_window_ms=s.rms_window_ms,
        attack_ms=s.attack_ms,
        release_ms=s.release_ms,
        tkeo_enabled=s.tkeo_enabled,
    )


def make_rolling(s: SpeedSettings) -> RollingNormalizerConfig:
    return RollingNormalizerConfig(window_seconds=s.rolling_window_seconds)


def _validate_baseline_mode(s: SpeedSettings, report: dict[str, Any]) -> None:
    channels = report["channels"]
    expected = (int(channels["left"]["channel_index"]) + 1,
                int(channels["right"]["channel_index"]) + 1)
    fs = float(report["sampling_rate_hz"])
    source_filter = FilterConfig.from_dict(report.get("config", {}).get("filter", {}))
    if ((s.left_channel, s.right_channel) != expected
            or not math.isclose(s.sampling_rate_hz, fs, abs_tol=0.01, rel_tol=0)
            or make_filter(s) != source_filter or s.input_units != "V"):
        raise ValueError(
            "threshold_mode=baseline only supports original channels "
            f"{expected[0]}/{expected[1]}, {fs:g} Hz, original filters and input_units=V. "
            "For a different sensor/80th channel, set threshold_mode=manual. "
            "Old calibration cannot be reused."
        )


def _uncalibrated_profile(side: str, position: int, active: bool, label: str) -> ChannelQualityProfile:
    return ChannelQualityProfile(
        side=side,
        channel_name=(label if active else "disabled"),
        channel_index=position - 1 if active else -1,
        baseline_status="uncalibrated",
        task_to_rest_q95_ratio=None,
        mains_fraction_45_55_hz=None,
        interval_q95_cv=None,


        quality_score=1.0 if active else 0.0,
        control_allowed=False,
        warnings=("New sensor requires separate rest/task calibration",),
    )


def new_interpreter(s: SpeedSettings, baseline_path: str | Path) -> FinalEMGInterpreter:
    rolling = make_rolling(s)
    if s.threshold_mode == "baseline":
        report = load_baseline_report(baseline_path)
        _validate_baseline_mode(s, report)
        processor = FinalEMGInterpreter.from_baseline_report(
            baseline_path, normalizer_config=rolling)


        processor.adaptive.indices = (0, 1)
        return processor


    adaptive = AdaptiveEMGInterpreter(
        sampling_rate_hz=s.sampling_rate_hz,
        left_channel_index=0,
        right_channel_index=1,
        left_threshold_rms=0.0,
        right_threshold_rms=0.0,
        left_quality=_uncalibrated_profile("left", s.left_channel, s.left_channel != 0, s.left_sensor_name),
        right_quality=_uncalibrated_profile("right", s.right_channel, s.right_channel != 0, s.right_sensor_name),
        filter_config=make_filter(s),
        normalizer_config=rolling,
    )

    monitor = SignalQualityConfig(
        signal_low_hz=s.low_hz, signal_high_hz=s.high_hz,
    )

    mains = MainsCancellerConfig()
    return FinalEMGInterpreter(adaptive, quality_config=monitor, mains_config=mains)


class ConfiguredSpeedProcessor:

    def __init__(self, settings: SpeedSettings, baseline_path: str | Path):
        self.settings = settings
        self.baseline_path = Path(baseline_path)
        self.interpreter: FinalEMGInterpreter | None = None
        self.publisher: Any = None
        self.detector: ContractionEventDetector | None = None
        self._bridge_error_reported = False
        self._detector_ready_reported = False
        self._runtime_path = Path(__file__).resolve().parents[1] / "params" / "speed_runtime_control.json"
        self._runtime_mtime_ns = -1
        self._runtime_recalibration = 0
        self._status_path = self._runtime_path.with_name("speed_runtime_status.json")
        self._last_status_write = 0.0
        self.last_wrist_samples = np.empty((0, 2), dtype=np.float64)
        self.last_cardiac_cancelled_samples = np.empty((0, 2), dtype=np.float64)
        self.cardiac_canceller = AdaptiveReferenceCanceller(settings.sampling_rate_hz)
        self.display_mode = settings.display_mode

    def prepare(self, sampling_rate_hz: float, channel_count: int) -> None:
        s = self.settings
        if not math.isclose(float(sampling_rate_hz), s.sampling_rate_hz, abs_tol=0.05, rel_tol=0):
            raise ValueError(
                f"Input rate {sampling_rate_hz:g} Hz != speed_configurator.json "
                f"{s.sampling_rate_hz:g} Hz. No automatic resampling."
            )
        required = max(s.left_channel, s.right_channel, s.left_wrist_channel, s.right_wrist_channel)
        if channel_count < required:
            raise ValueError(
                f"Input has {channel_count} channels, settings require channel {required} "
                "(channels numbered from 1). Check LSL bridge layout."
            )
        self.interpreter = new_interpreter(s, self.baseline_path)
        self.detector = ContractionEventDetector(
            s.sampling_rate_hz,
            settings=s.event_detector,
            enabled=(s.left_channel != 0, s.right_channel != 0),
        )
        self._bridge_error_reported = False
        self._detector_ready_reported = False
        if self.publisher is not None:
            self.publisher.close()
            self.publisher = None
        if s.bridge_enabled:
            from Bridge.emg_game_bridge import GameBridgePublisher
            self.publisher = GameBridgePublisher(host=s.bridge_host, port=s.bridge_port)
        print(
            "SPEED config: rate={:g}Hz source={}@{} L={} R={} wrists={}/{} mode={} Bridge={}".format(
                s.sampling_rate_hz, s.source_stream, s.source_service,
                s.left_channel, s.right_channel, s.left_wrist_channel, s.right_wrist_channel, s.threshold_mode,
                "enabled" if s.bridge_enabled else "disabled"), flush=True)

    def _apply_runtime_control(self, channel_count: int) -> None:
        try:
            stat = self._runtime_path.stat()
        except FileNotFoundError:
            return
        if stat.st_mtime_ns == self._runtime_mtime_ns:
            return
        try:
            with self._runtime_path.open("r", encoding="utf-8") as file:
                control = json.load(file)
            if not isinstance(control, dict):
                raise ValueError("runtime control must be a JSON object")
            s = self.settings
            filt = control.get("filter", {})
            channels = control.get("channels", {})
            artifact = control.get("artifact_cancellation", {})
            if not isinstance(filt, dict) or not isinstance(channels, dict) or not isinstance(artifact, dict):
                raise ValueError("runtime filter/channels/artifact_cancellation must be objects")
            updated = replace(
                s,
                low_hz=float(filt.get("low_hz", s.low_hz)),
                high_hz=float(filt.get("high_hz", s.high_hz)),
                notch_hz=float(filt.get("notch_hz", s.notch_hz)),
                notch_q=float(filt.get("notch_q", s.notch_q)),
                filter_order=int(filt.get("order", s.filter_order)),
                rms_window_ms=float(filt.get("rms_window_ms", s.rms_window_ms)),
                attack_ms=float(filt.get("attack_ms", s.attack_ms)),
                release_ms=float(filt.get("release_ms", s.release_ms)),
                tkeo_enabled=bool(filt.get("tkeo_enabled", s.tkeo_enabled)),
                left_wrist_channel=int(channels.get("left_wrist_channel", s.left_wrist_channel)),
                right_wrist_channel=int(channels.get("right_wrist_channel", s.right_wrist_channel)),
                cardiac_cancellation_enabled=bool(artifact.get("cardiac_enabled", s.cardiac_cancellation_enabled)),
                display_mode=str(control.get("display_mode", s.display_mode)),
            )
            validate_settings(updated)
            required = max(updated.left_channel, updated.right_channel,
                           updated.left_wrist_channel, updated.right_wrist_channel)
            if channel_count < required:
                raise ValueError(f"runtime mapping requires channel {required}, input has {channel_count}")
            filter_changed = make_filter(updated) != make_filter(s)
            mapping_changed = (
                updated.left_wrist_channel != s.left_wrist_channel
                or updated.right_wrist_channel != s.right_wrist_channel
            )
            cardiac_changed = updated.cardiac_cancellation_enabled != s.cardiac_cancellation_enabled
            self.settings = updated
            self.display_mode = updated.display_mode
            if filter_changed and self.interpreter is not None:
                replacement = NoiseSuppressor(updated.sampling_rate_hz, make_filter(updated))
                self.interpreter.noise_suppressor = replacement
                self.interpreter.adaptive.front_end = replacement
                self.interpreter.quality_monitor = SignalQualityMonitor(
                    updated.sampling_rate_hz,
                    SignalQualityConfig(signal_low_hz=updated.low_hz, signal_high_hz=updated.high_hz),
                )
                self.interpreter.reset()
            if mapping_changed or cardiac_changed:
                self.cardiac_canceller.reset()
            if mapping_changed:
                print(
                    f"SPEED wrist mapping applied: left={updated.left_wrist_channel}, "
                    f"right={updated.right_wrist_channel}", flush=True
                )
            recalibration = int(control.get("recalibrate", self._runtime_recalibration))
            if recalibration != self._runtime_recalibration:
                if self.detector is not None:
                    self.detector.reset()
                if self.interpreter is not None:
                    self.interpreter.reset()
                self._detector_ready_reported = False
                self._runtime_recalibration = recalibration
                print("SPEED quiet calibration restarted from GUI", flush=True)
            self._runtime_mtime_ns = stat.st_mtime_ns
        except Exception as exc:
            print(f"SPEED runtime settings rejected: {exc}", flush=True)
            self._runtime_mtime_ns = stat.st_mtime_ns

    def _write_runtime_status(self, raw: np.ndarray, envelope: np.ndarray) -> None:
        import time
        now = time.monotonic()
        if now - self._last_status_write < 0.2:
            return
        self._last_status_write = now
        payload = {
            "left_raw": float(raw[-1, 0]) if raw.size else 0.0,
            "right_raw": float(raw[-1, 1]) if raw.size else 0.0,
            "left_wrist_raw": float(self.last_wrist_samples[-1, 0]) if self.last_wrist_samples.size else 0.0,
            "right_wrist_raw": float(self.last_wrist_samples[-1, 1]) if self.last_wrist_samples.size else 0.0,
            "left_filtered": float(envelope[-1, 0]) if envelope.size else 0.0,
            "right_filtered": float(envelope[-1, 1]) if envelope.size else 0.0,
            "tkeo_enabled": self.settings.tkeo_enabled,
            "cardiac_cancellation_enabled": self.settings.cardiac_cancellation_enabled,
            "left_wrist_channel": self.settings.left_wrist_channel,
            "right_wrist_channel": self.settings.right_wrist_channel,
            "display_mode": self.display_mode,
            "debug_output_name": "emg_debug_signal",
        }
        temporary = self._status_path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(payload), encoding="utf-8")
            temporary.replace(self._status_path)
        except OSError:
            pass

    def process(self, matrix: np.ndarray, timestamps_ns: np.ndarray | None):
        if self.interpreter is None:
            raise RuntimeError("SPEED not prepared")
        raw = np.asarray(matrix, dtype=np.float64)
        self._apply_runtime_control(raw.shape[1] if raw.ndim == 2 else 0)
        s = self.settings
        if raw.ndim != 2:
            raise ValueError(f"Expected [samples,channels], got {raw.shape}")
        selected = np.zeros((raw.shape[0], 2), dtype=np.float64)
        for channel, index in enumerate(s.source_indices):
            if index is not None:
                selected[:, channel] = raw[:, index] * s.unit_scale
        self.last_wrist_samples = np.zeros((raw.shape[0], 2), dtype=np.float64)
        for channel, position in enumerate((s.left_wrist_channel, s.right_wrist_channel)):
            if position:
                self.last_wrist_samples[:, channel] = raw[:, position - 1] * s.unit_scale
        if s.cardiac_cancellation_enabled:
            selected = self.cardiac_canceller.process(selected, self.last_wrist_samples)
        else:
            self.cardiac_canceller.reset()
        self.last_cardiac_cancelled_samples = selected.copy()
        frame = self.interpreter.process_block(selected, timestamps_ns)

        envelope = np.column_stack((frame.left_rms, frame.right_rms))
        noise = self.interpreter.noise_suppressor
        filtered_stage = noise.last_filtered_samples
        tkeo_stage = noise.last_tkeo_samples
        self._write_runtime_status(selected, envelope)

        envelope[~np.isfinite(selected).all(axis=1)] = np.nan
        if self.detector is None:
            raise RuntimeError("Contraction detector was not prepared")
        events, pulses = self.detector.process(
            envelope,
            timestamps_ns=timestamps_ns,
            valid_mask=None,
        )
        if events:
            for event in events:
                print(
                    f"EVENT: {event.arm}, "
                    f"strength={event.strength:.3f}, "
                    f"peak={event.peak_rms * 1e6:.3f} uV",
                    flush=True
                )
        enabled = (s.left_channel != 0, s.right_channel != 0)
        ready = self.detector.ready
        if not self._detector_ready_reported and all(ready[i] or not enabled[i] for i in range(2)):
            baseline_text = ", ".join(
                f"{arm}={value:.3g} V" for arm, value, active in zip(
                    ("left", "right"), self.detector.max_noise, enabled
                ) if active and value is not None
            )
            print(
                "QuasiGame contraction detector ready after quiet calibration "
                f"({self.settings.event_detector.calibration_seconds:g}s); max_noise RMS: {baseline_text}",
                flush=True,
            )
            self._detector_ready_reported = True
        if self.publisher is not None and events:
            try:
                self.publisher.publish_events(events)
            except Exception as exc:
                if not self._bridge_error_reported:
                    print(f"QuasiGame Bridge error: {exc!r}", flush=True)
                    self._bridge_error_reported = True


        if self.display_mode == "cardiac_cancelled":
            debug_signal = self.last_cardiac_cancelled_samples
        elif self.display_mode == "filtered":
            debug_signal = filtered_stage
        elif self.display_mode == "tkeo":
            debug_signal = tkeo_stage
        elif self.display_mode == "envelope":
            debug_signal = envelope
        else:
            debug_signal = pulses
        if debug_signal.shape != pulses.shape:
            raise RuntimeError(
                f"Diagnostic stage {self.display_mode!r} has shape {debug_signal.shape}; "
                f"expected {pulses.shape}"
            )
        return pulses, debug_signal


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
            rate = float(channels.SI.samplingRate)
            count = int(channels.SI.channels)
            self._adapter.prepare(rate, count)
            self._output_si = (
                si.Channels(channels=1, samplingRate=rate),
                si.Channels(channels=1, samplingRate=rate),
                si.Channels(channels=2, samplingRate=rate),
            )
            return self._output_si

        def online(self, channels: db.Channels):
            if self._output_si is None:
                raise RuntimeError("Configured SPEED is not prepared")
            strengths, debug_signal = self._adapter.process(np.asarray(channels), channels.TS)
            if strengths.ndim != 2 or strengths.shape[1] != 2:
                raise RuntimeError(f"Expected two contraction-event columns, got {strengths.shape}")
            if debug_signal.ndim != 2 or debug_signal.shape[1] != 2:
                raise RuntimeError(f"Expected two diagnostic columns, got {debug_signal.shape}")
            return (
                db.Channels(self._output_si[0], channels.TS, strengths[:, 0:1]),
                db.Channels(self._output_si[1], channels.TS, strengths[:, 1:2]),
                db.Channels(self._output_si[2], channels.TS, debug_signal),
            )

    left_output, right_output, debug_output = _ConfiguredTransform().call(resonance.input(0))
    resonance.createOutput(left_output, "left_contraction_event")
    resonance.createOutput(right_output, "right_contraction_event")
    resonance.createOutput(debug_output, "emg_debug_signal")
