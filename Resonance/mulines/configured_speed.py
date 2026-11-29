from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from adaptive_normalizer import (
    AdaptiveEMGInterpreter,
    ChannelQualityProfile,
    RollingNormalizerConfig,
    load_baseline_report,
)
from emg_interpreter import FilterConfig, TKEOFrontEnd
from final_emg_interpreter import FinalEMGInterpreter
from noise_quality import MainsCancellerConfig, SignalQualityConfig
from contraction_detector import ContractionDetectorSettings, ContractionEventDetector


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
    filter_method: str = "rms"
    secondary_channel: int = 0

    @property
    def paired_arm_index(self) -> int:
        return 0 if self.left_channel else 1

    @property
    def sensor_channels(self) -> tuple[int, int]:
        if self.filter_method == "tkeo":
            return (self.left_channel or self.right_channel, self.secondary_channel)
        return (self.left_channel, self.right_channel)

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
    for section in ("source", "channels", "filter", "normalization", "bridge", "game", "event_detection"):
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
        secondary_channel=integer("channels", "secondary_channel", 0),
        filter_method=txt("filter", "method", "rms").lower(),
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
    if s.threshold_mode not in ("baseline", "manual"):
        raise ValueError("normalization.threshold_mode must be baseline or manual")
    if s.filter_method not in ("rms", "tkeo"):
        raise ValueError("filter.method must be rms or tkeo")
    if s.filter_method == "tkeo":
        if s.left_channel and s.right_channel:
            raise ValueError("TKEO needs two sensors on one arm: set the other arm's channel to 0")
        primary, secondary = s.sensor_channels
        if secondary <= 0 or secondary == primary:
            raise ValueError("TKEO needs a distinct, positive channels.secondary_channel")
        if s.threshold_mode != "manual":
            raise ValueError("TKEO uses its own rest calibration; select normalization.threshold_mode=manual")
    elif s.secondary_channel:
        raise ValueError("channels.secondary_channel requires filter.method=tkeo")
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
        self.tkeo: TKEOFrontEnd | None = None
        self.publisher: Any = None
        self.detector: ContractionEventDetector | None = None
        self._bridge_error_reported = False
        self._detector_ready_reported = False

    def prepare(self, sampling_rate_hz: float, channel_count: int) -> None:
        s = self.settings
        if not math.isclose(float(sampling_rate_hz), s.sampling_rate_hz, abs_tol=0.05, rel_tol=0):
            raise ValueError(
                f"Input rate {sampling_rate_hz:g} Hz != speed_configurator.json "
                f"{s.sampling_rate_hz:g} Hz. No automatic resampling."
            )
        required = max(s.sensor_channels)
        if channel_count < required:
            raise ValueError(
                f"Input has {channel_count} channels, settings require channel {required} "
                "(channels numbered from 1). Check LSL bridge layout."
            )
        if s.filter_method == "tkeo":
            self.tkeo = TKEOFrontEnd(s.sampling_rate_hz, make_filter(s))
        else:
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
            "SPEED config: rate={:g}Hz source={}@{} L={} R={} filter={} channels={} mode={} Bridge={}".format(
                s.sampling_rate_hz, s.source_stream, s.source_service,
                s.left_channel, s.right_channel, s.filter_method, s.sensor_channels, s.threshold_mode,
                "enabled" if s.bridge_enabled else "disabled"), flush=True)

    def process(self, matrix: np.ndarray, timestamps_ns: np.ndarray | None):
        pulses, _ = self.process_with_envelope(matrix, timestamps_ns)
        return pulses

    def process_with_envelope(self, matrix: np.ndarray, timestamps_ns: np.ndarray | None):
        if self.detector is None:
            raise RuntimeError("SPEED not prepared")
        s = self.settings
        raw = np.asarray(matrix, dtype=np.float64)
        if raw.ndim != 2:
            raise ValueError(f"Expected [samples,channels], got {raw.shape}")
        if self.tkeo is not None:
            primary, secondary = s.sensor_channels
            selected = raw[:, [primary - 1, secondary - 1]] * s.unit_scale
            sensor_envelopes = self.tkeo.process(selected, timestamps_ns)
            envelope = np.zeros_like(sensor_envelopes)
            envelope[:, s.paired_arm_index] = sensor_envelopes.mean(axis=1)
        else:
            selected = np.zeros((raw.shape[0], 2), dtype=np.float64)
            for channel, index in enumerate(s.source_indices):
                if index is not None:
                    selected[:, channel] = raw[:, index] * s.unit_scale
            frame = self.interpreter.process_block(selected, timestamps_ns)
            envelope = np.column_stack((frame.left_rms, frame.right_rms))

        envelope[~np.isfinite(selected).all(axis=1)] = np.nan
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
                f"({self.settings.event_detector.calibration_seconds:g}s); max_noise: {baseline_text}",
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


        return pulses, envelope


def build_configured_speed(settings_path: str | Path, baseline_path: str | Path) -> None:

    import resonance
    import resonance.db as db
    import resonance.si as si
    from resonance.internal import Processor

    settings = read_settings(settings_path)
    baseline = Path(baseline_path)

    class _ConfiguredTransform(Processor):
        def __init__(self) -> None:
            self._adapter = ConfiguredSpeedProcessor(settings, baseline)
            self._output_si: tuple[Any, Any] | None = None

        def prepare(self, channels: db.Channels):
            if not isinstance(channels, db.Channels):
                raise TypeError("SPEED expects a numeric Channels stream")
            rate = float(channels.SI.samplingRate)
            count = int(channels.SI.channels)
            self._adapter.prepare(rate, count)
            self._output_si = (
                si.Channels(channels=1, samplingRate=rate),
                si.Channels(channels=1, samplingRate=rate),
            )
            return self._output_si

        def online(self, channels: db.Channels):
            if self._output_si is None:
                raise RuntimeError("Configured SPEED is not prepared")
            pulses, envelope = self._adapter.process_with_envelope(np.asarray(channels), channels.TS)
            if settings.filter_method == "tkeo":
                arm = settings.paired_arm_index
                traces = (envelope[:, arm] * 1e6, pulses[:, arm])
            else:
                traces = (pulses[:, 0], pulses[:, 1])
            return tuple(
                db.Channels(output_si, channels.TS, trace[:, None])
                for output_si, trace in zip(self._output_si, traces)
            )

    outputs = _ConfiguredTransform().call(resonance.input(0))
    if settings.filter_method == "tkeo":
        arm = ("left", "right")[settings.paired_arm_index]
        names = (f"{arm}_tkeo_envelope_uv", f"{arm}_contraction_event")
    else:
        names = ("left_contraction_event", "right_contraction_event")
    for output, name in zip(outputs, names):
        resonance.createOutput(output, name)
