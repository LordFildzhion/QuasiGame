"""Streaming orchestration for the independent EMG processing stages.

Resonance owns acquisition, LSL connectivity, UI and plotting. It supplies
source blocks to this pipeline and consumes the returned intermediate signals.
Stage 1 optionally applies the experimental per-hand NLMS common-component
canceller. It is disabled by default because correlated muscle activity may
also be useful EMG.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np

try:
    from .pipeline import InputRouter, layout_from_dict
    from .common_mode_stage import PerHandCommonModeStage
    from .filtering_stage import FilterConfig, PerHandFilteringStage
    from .tkeo_stage import PerHandTkeoStage, TkeoConfig
    from .envelope_stage import EnvelopeConfig, PerHandEnvelopeStage
    from .contraction_detector_stage import DetectorConfig, PerHandContractionDetector
    from .game_events import ContractionGameCalibrator, GameContractionEvent
except ImportError:
    from pipeline import InputRouter, layout_from_dict
    from common_mode_stage import PerHandCommonModeStage
    from filtering_stage import FilterConfig, PerHandFilteringStage
    from tkeo_stage import PerHandTkeoStage, TkeoConfig
    from envelope_stage import EnvelopeConfig, PerHandEnvelopeStage
    from contraction_detector_stage import DetectorConfig, PerHandContractionDetector
    from game_events import ContractionGameCalibrator, GameContractionEvent


PREVIEW_STAGES = (
    "raw", "common_mode", "filtered", "tkeo", "rectified", "envelope",
    "detector", "hand_strength"
)


@dataclass(frozen=True)
class PipelineResult:
    timestamps_ns: np.ndarray
    right: Mapping[str, np.ndarray]
    left: Mapping[str, np.ndarray]
    detection: Any
    sampling_rate_hz: float
    detector_ready: Mapping[str, bool]
    game_events: tuple[GameContractionEvent, ...]
    game_calibration: Mapping[str, tuple[int, int, float | None]]


class LiveEmgPipeline:
    """Stateful streaming chain. Call process once for every contiguous LSL block."""

    def __init__(self, config: Mapping[str, Any]) -> None:
        self.config = dict(config)
        self.layout = layout_from_dict(self.config)
        self.sampling_rate_hz = self.layout.sampling_rate_hz
        stages = self.config.get("stages", {})
        if not isinstance(stages, Mapping):
            raise ValueError("stages must be a JSON object")

        cm = dict(stages.get("common_mode", {}))
        self.common_mode = PerHandCommonModeStage(
            self.sampling_rate_hz,
            enabled=bool(cm.get("enabled", False)),
            algorithm=str(cm.get("algorithm", "car")),
            car_strength=float(cm.get("car_strength", 0.5)),
            filter_length_ms=float(cm.get("filter_length_ms", 120.0)),
            adaptation_rate=float(cm.get("adaptation_rate", 0.015)),
            reference_mean_seconds=float(cm.get("reference_mean_seconds", 0.5)),
        )
        f = dict(stages.get("filtering", {}))
        self.filtering = PerHandFilteringStage(
            self.sampling_rate_hz,
            FilterConfig(
                low_hz=float(f.get("low_hz", 20.0)),
                high_hz=float(f.get("high_hz", 200.0)),
                notch_hz=float(f.get("notch_hz", 50.0)),
                notch_q=float(f.get("notch_q", 30.0)),
                order=int(f.get("order", 4)),
                enabled=bool(f.get("enabled", True)),
            ),
        )
        t = dict(stages.get("tkeo", {}))
        self.tkeo = PerHandTkeoStage(TkeoConfig(enabled=bool(t.get("enabled", True))))
        e = dict(stages.get("envelope", {}))
        self.envelope = PerHandEnvelopeStage(
            self.sampling_rate_hz,
            EnvelopeConfig(
                cutoff_hz=float(e.get("cutoff_hz", 5.0)),
                order=int(e.get("order", 2)),
                rectification=str(e.get("rectification", "positive")),
                enabled=bool(e.get("enabled", True)),
            ),
        )
        d = dict(stages.get("contraction_detector", {}))
        # The detector is meaningful only for the expected TKEO energy envelope.
        # If either upstream stage is bypassed, leave detection inactive rather
        # than silently applying V^2 thresholds to a signal in different units.
        detector_dependencies_ok = (
            bool(t.get("enabled", True)) and bool(e.get("enabled", True))
        )
        self.detector_dependencies_ok = detector_dependencies_ok
        self.detector = PerHandContractionDetector(
            self.sampling_rate_hz,
            DetectorConfig(
                baseline_seconds=float(d.get("baseline_seconds", 1.0)),
                onset_sigma=float(d.get("onset_sigma", 4.0)),
                offset_sigma=float(d.get("offset_sigma", 2.0)),
                min_threshold_v2=float(d.get("min_threshold_v2", 1e-12)),
                min_on_ms=float(d.get("min_on_ms", 25.0)),
                min_off_ms=float(d.get("min_off_ms", 60.0)),
                refractory_ms=float(d.get("refractory_ms", 100.0)),
                enabled=bool(d.get("enabled", True)) and detector_dependencies_ok,
            ),
        )
        self.router = InputRouter(self.layout)
        # Running peak of each hand's envelope during the current detected
        # contraction. One scalar is exposed per hand; the adapter duplicates
        # it into the two legacy muscle slots to preserve the 4-channel stream.
        self._right_strength_peak = 0.0
        self._left_strength_peak = 0.0
        self.game_calibrator = ContractionGameCalibrator(int(self.config.get("_game_calibration_repetitions", 3)))

    def reset(self) -> None:
        """Reset all streaming state after a source discontinuity or config change."""
        self.common_mode.reset()
        self.filtering.reset()
        self.tkeo.reset()
        self.envelope.reset()
        self.detector.reset()
        self._right_strength_peak = 0.0
        self._left_strength_peak = 0.0
        self.game_calibrator.reset()

    def recalibrate(self) -> None:
        """Restart only the detector's quiet-baseline calibration."""
        self.detector.reset()
        self._right_strength_peak = 0.0
        self._left_strength_peak = 0.0
        self.game_calibrator.reset()

    @staticmethod
    def _update_hand_strength(envelope: np.ndarray, detection: Any,
                              previous_peak: float) -> tuple[np.ndarray, float]:
        """Track the maximum active-muscle envelope over one hand contraction."""
        values = np.asarray(envelope, dtype=np.float64)
        active_channels = np.asarray(detection.channel_active, dtype=bool)
        hand_active = np.asarray(detection.active, dtype=bool)
        if values.shape != active_channels.shape or values.ndim != 2 or values.shape[1] != 2:
            raise ValueError("envelope and detector channel states must have matching [samples, 2] shapes")
        if hand_active.shape != (len(values),):
            raise ValueError("hand detector state must have shape [samples]")

        strength = np.zeros(len(values), dtype=np.float64)
        peak = float(previous_peak)
        for index in range(len(values)):
            if not hand_active[index]:
                peak = 0.0
                continue
            active_values = values[index, active_channels[index]]
            if active_values.size:
                peak = max(peak, float(np.max(active_values)))
            strength[index] = peak
        return strength, peak

    @staticmethod
    def _hand_preview(raw: np.ndarray, common_mode: np.ndarray,
                      filtered: np.ndarray, tkeo: np.ndarray,
                      rectified: np.ndarray, envelope: np.ndarray,
                      detection: Any, hand_strength: np.ndarray) -> dict[str, np.ndarray]:
        return {
            "raw": np.asarray(raw).copy(),
            "common_mode": np.asarray(common_mode).copy(),
            "filtered": np.asarray(filtered).copy(),
            "tkeo": np.asarray(tkeo).copy(),
            "rectified": np.asarray(rectified).copy(),
            "envelope": np.asarray(envelope).copy(),
            "detector": np.asarray(detection.channel_active, dtype=np.float64),
            "threshold_high": np.asarray(detection.threshold_high_v2).copy(),
            "threshold_low": np.asarray(detection.threshold_low_v2).copy(),
            "hand_active": np.asarray(detection.active, dtype=np.float64),
            # Running peak of the envelope from contraction onset to current
            # sample. One hand-level value, duplicated into legacy two slots.
            "hand_strength": np.repeat(np.asarray(hand_strength)[:, None], 2, axis=1),
        }

    def recalibrate_game(self) -> None:
        """Restart per-hand maximum-contraction calibration without resetting DSP."""
        self.game_calibrator.reset()

    def process(self, samples: np.ndarray, timestamps_ns: np.ndarray,
                sampling_rate_hz: float | None = None) -> PipelineResult:
        source = self.router.process(samples, timestamps_ns, sampling_rate_hz)
        common = self.common_mode.process(source)
        filtered = self.filtering.process(
            common.right.common_mode_cancelled_v,
            common.left.common_mode_cancelled_v if common.left.enabled else None,
        )
        tkeo = self.tkeo.process(filtered)
        envelope = self.envelope.process(tkeo)
        detection = self.detector.process(envelope)

        right_strength, self._right_strength_peak = self._update_hand_strength(
            envelope.right.envelope_v2, detection.right, self._right_strength_peak
        )
        left_strength, self._left_strength_peak = self._update_hand_strength(
            envelope.left.envelope_v2, detection.left, self._left_strength_peak
        )

        game_events: list[GameContractionEvent] = []
        for index, timestamp_ns in enumerate(source.timestamps_ns):
            right_event = self.game_calibrator.process(
                "right", bool(detection.right.active[index]),
                float(right_strength[index]), int(timestamp_ns),
            )
            left_event = self.game_calibrator.process(
                "left", bool(detection.left.active[index]),
                float(left_strength[index]), int(timestamp_ns),
            )
            if right_event is not None:
                game_events.append(right_event)
            if left_event is not None:
                game_events.append(left_event)

        right = self._hand_preview(
            source.right.samples_v, common.right.common_mode_cancelled_v,
            filtered.right.filtered_v,
            tkeo.right.tkeo_v2, envelope.right.rectified_v2,
            envelope.right.envelope_v2, detection.right, right_strength,
        )
        left = self._hand_preview(
            source.left.samples_v, common.left.common_mode_cancelled_v,
            filtered.left.filtered_v,
            tkeo.left.tkeo_v2, envelope.left.rectified_v2,
            envelope.left.envelope_v2, detection.left, left_strength,
        )
        return PipelineResult(
            timestamps_ns=source.timestamps_ns,
            right=right,
            left=left,
            detection=detection,
            sampling_rate_hz=self.sampling_rate_hz,
            detector_ready={
                "right": detection.right.ready,
                "left": detection.left.ready,
            },
            game_events=tuple(game_events),
            game_calibration={
                "right": self.game_calibrator.progress("right"),
                "left": self.game_calibrator.progress("left"),
            },
        )
