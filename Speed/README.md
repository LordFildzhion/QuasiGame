# SPEED — standalone EMG processing module

SPEED is separated from the Resonance runtime.

- `Speed/`: signal-processing pipeline, settings, GUI, diagnostics and tests.
- `Resonance/`: acquisition, Resonance Python Engine bootstrap and a thin adapter.
- `Bridge/`: game transport.

## New pipeline foundation

`pipeline.py` is the first clean stage: validated source input and channel routing only.

Each hand has two independent input channels:
- flexor
- extensor

The router returns one two-column sensor pair per hand, with columns always ordered `[flexor, extensor]`. The game-facing concept remains one contraction-event output per hand, but event detection is deliberately not part of this first stage.

The current known right-hand wiring is flexor=66, extensor=67. Left-hand inputs are set to 0 (disabled) until their actual source channel numbers are confirmed. Do not infer those numbers from the right-hand pair.

Input blocks are checked for shape, channel count, numeric finite samples, integer monotonic nanosecond timestamps and matching sampling rate. Values are converted to volts; samples and timestamps are otherwise preserved. No samples are filtered, interpolated, smoothed, or dropped.

The new proposed layout is `config/pipeline_config.json`. The old `speed_configurator.json` and runtime remain temporarily intact so this input-stage refactor can be tested independently before wiring it into Resonance.

## Stage 1 — per-hand common-component suppression

`common_mode_stage.py` adds an optional NLMS stage after routing. It creates one independent adaptive canceller for the right-hand flexor/extensor pair and another for the left-hand pair. Within a hand, flexor and extensor are mutual references; adaptive state is never shared between hands.

The stage preserves both the raw pair and the processed pair. It is disabled by default because correlated activity can include useful muscle EMG as well as unwanted common artifacts. Enabling/disabling it resets its adaptive state. Disabled hands pass through as explicitly disabled zero-filled inputs.

This is currently a standalone processing stage with unit tests. It is **not yet wired into the existing SPEED GUI or Resonance runtime**, so current application behavior is unchanged. GUI/runtime integration follows after the new stages and channel layout are established.

Run tests from repository root:
```bash
PYTHONPATH=Speed python -m unittest discover -s Speed/tests -p "test_pipeline.py" -v
PYTHONPATH=Speed python -m unittest discover -s Speed/tests -p "test_common_mode_stage.py" -v
```


## Stage 2 — clean causal filtering

`filtering_stage.py` is a new implementation and does not import or reuse any
legacy SPEED signal-processing module. It accepts a two-column sensor pair per
hand in `[flexor, extensor]` order and applies:
- a causal Butterworth band-pass filter;
- an optional mains-frequency notch filter (`notch_hz: 0` disables it);
- independent filter state for each sensor channel and each hand;
- state continuity across consecutive data blocks, so block boundaries do not
  restart the filters.

The stage returns both raw and filtered arrays. It validates frequency limits,
array shape and finite samples. It can be disabled for exact pass-through.
The new settings live under `stages.filtering` in
`config/pipeline_config.json`.

This is a standalone Stage 2 module. It intentionally does not depend on the
legacy SPEED filters, the legacy runtime, or the existing Stage 1 NLMS code.
It is not yet connected to the live Resonance runtime or GUI. Do not interpret
its presence in the config as proof that the running application uses it.

Run its tests from the repository root:
```bash
PYTHONPATH=. python -m unittest discover -s Speed/tests -p "test_filtering_stage.py" -v
```


## Stage 3 — Teager-Kaiser energy operator (TKEO)

`tkeo_stage.py` is a new streaming implementation of the discrete operator
`x[n]^2 - x[n-1] * x[n+1]`. It receives Stage 2 filtered samples and keeps
separate history for each sensor channel and hand. The operator is signed:
negative estimates are preserved here rather than silently rectified.

The implementation is causal and emits the estimate for the centre sample
when the following sample arrives (one-sample latency). The first two output
positions after reset are zero while the three-sample window is being filled.
The stage can be disabled for exact pass-through. It does not import legacy
SPEED processing modules.

## Stage 4 — EMG energy envelope

`envelope_stage.py` receives Stage 3 TKEO values (in V²), rectifies them and
applies a causal low-pass Butterworth filter. The default rectification is
`positive` (negative TKEO values are clipped to zero); `absolute` is also
available. Default low-pass cutoff is 5 Hz with order 2. Filter history is
independent per sensor channel and hand and is retained across blocks.

The output envelope remains in V². This is an energy envelope, not a voltage
envelope. Both stages are standalone and are not yet connected to the live
Resonance runtime or GUI.

Run the new tests from the repository root:
```bash
PYTHONPATH=. python -m unittest discover -s Speed/tests -p "test_tkeo_stage.py" -v
PYTHONPATH=. python -m unittest discover -s Speed/tests -p "test_envelope_stage.py" -v
```


## Stage 5 — adaptive contraction detector

`contraction_detector_stage.py` detects muscle activation from the Stage 4
energy envelope. It is a causal, streaming CFAR-style double-threshold detector,
not a single fixed amplitude comparison:

- Each muscle channel has its own rolling rest baseline.
- Baseline centre and spread are estimated robustly with median and MAD
  (MAD is scaled to a standard-deviation estimate).
- The onset threshold is higher than the offset threshold (hysteresis).
- An onset must remain above threshold for `min_on_ms`; release must remain
  below the lower threshold for `min_off_ms`.
- A refractory interval suppresses immediate retriggering.
- Baseline adaptation is frozen around a candidate contraction and while
  the channel is active, reducing the chance that a contraction is learned as
  the new resting level.
- Flexor and extensor have independent states. The hand emits one onset event
  when either channel becomes active; channel-level activity is still exposed.

The first `baseline_seconds` of each enabled channel are used as rest
calibration. Keep the muscles relaxed during this initial period. The detector
reports the onset sample backdated to the first above-threshold sample, while
the event is emitted only after the minimum-on confirmation interval. This
adds confirmation latency but avoids reacting to short spikes.

Default settings are under `stages.contraction_detector` in
`config/pipeline_config.json`: 1 s baseline, 4-MAD onset, 2-MAD offset,
25 ms minimum onset, 60 ms minimum release and 100 ms refractory interval.
The absolute threshold floor is expressed in V² because the input is the
TKEO-derived energy envelope.

Run tests from the repository root:
```bash
PYTHONPATH=. python -m unittest discover -s Speed/tests -p "test_contraction_detector_stage.py" -v
```

This is a standalone Stage 5 implementation. It is not yet connected to
Resonance or the GUI. Thresholds and timing should be tuned against actual
recordings from the NVX136 sensors before relying on it for gameplay.
