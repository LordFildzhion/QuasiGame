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
