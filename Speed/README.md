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

Run tests from repository root:
```bash
python -m unittest discover -s Speed/tests -p "test_pipeline.py" -v
```
