# SPEED — standalone EMG processing module

SPEED is separated from the Resonance runtime.

- `Speed/`: clean signal-processing pipeline, live diagnostic GUI, configuration and tests.
- `Resonance/`: NVX136/LSL acquisition environment and the existing Resonance runtime.
- `Bridge/`: game transport. The new lab does not publish to Bridge until the detector is validated.

## Live EMG Pipeline Lab

Run `Start_EMG_Lab.bat` from the repository root (Windows), or run:

```bash
python Speed/pipeline_gui.py --root .
```

The lab connects directly to the LSL stream named in `Speed/config/pipeline_config.json`
(default: `NVX136_Data`) through `pylsl`. It reads blocks from the live stream and
passes them through the new pipeline:

1. Input validation, unit conversion and channel routing.
2. Common-component suppression — currently bypassed deliberately.
3. Butterworth band-pass and optional mains-frequency Notch.
4. Streaming TKEO.
5. Rectification and low-pass energy envelope.
6. Adaptive double-threshold contraction detector.

The GUI provides:
- editable LSL stream, sampling rate, units and per-hand flexor/extensor channel mapping;
- enable/disable controls and parameter fields for filtering, TKEO, envelope and detector;
- independent preview checkboxes for each pipeline stage (preview toggles never disable processing);
- per-parameter tooltips explaining purpose and units;
- apply/save settings and restart of detector baseline calibration;
- live status for calibration and contraction state.

Channel numbers are 1-based; 0 disables a hand, and both channels for a hand must be
configured together. The LSL nominal sampling rate must match the configured rate;
the lab does not resample data. Keep the muscles relaxed during the detector's initial
baseline calibration.

Stage 1 is shown as a pass-through and cannot be enabled in this GUI. The previous
NLMS implementation depends on legacy signal-processing code and is intentionally
not used by the new chain. It must be independently rewritten and validated before
it can be enabled.

If TKEO or the envelope is disabled, the detector is automatically disabled because
its configured absolute threshold is defined for the TKEO-derived V² energy envelope.
The preview of a stage is independent from its processing toggle: hiding a graph
does not alter the signal sent to later stages.

**Scope:** this lab is for live acquisition and validation of real NVX136 recordings.
It does not yet send contraction events to the game Bridge and does not replace or
modify the existing Resonance game runtime. This separation prevents an unvalidated
detector from controlling gameplay.

Install dependencies into the Python environment used by the lab by running
`Install_EMG_Lab.bat` once from the repository root. It uses the bundled
`Resonance/python/python.exe` when present; otherwise it uses the system Python.

The GUI requires PyQt5 and Matplotlib. Live acquisition requires `pylsl` and a
working Lab Streaming Layer runtime/library on the machine. If `pylsl` reports
that the native LSL library cannot be loaded, install the matching Windows
`liblsl` runtime and retry.

## Pipeline foundation

`pipeline.py` validates source blocks and routes two independent sensor channels
per hand. The output order is always `[flexor, extensor]`. Values are converted to
volts; timestamps must be integer nanoseconds and strictly increasing.

The current known right-hand wiring is flexor=66, extensor=67. Left-hand inputs
remain disabled (0) until their actual source channel numbers are confirmed.
Do not infer those numbers from the right-hand pair.

## Stage 2 — clean causal filtering

`filtering_stage.py` is a new implementation and does not import or reuse any
legacy SPEED signal-processing module. It applies a causal Butterworth band-pass
and an optional mains-frequency notch. Filter state is independent for every
sensor channel and hand and persists across blocks. The stage can be disabled
for exact pass-through.

## Stage 3 — Teager-Kaiser energy operator (TKEO)

`tkeo_stage.py` computes `x[n]^2 - x[n-1] * x[n+1]` with independent streaming
state for every channel and hand. It is causal and has one-sample latency. Signed
values are preserved; rectification is performed in Stage 4.

## Stage 4 — EMG energy envelope

`envelope_stage.py` rectifies Stage 3 TKEO values and applies a causal low-pass
Butterworth filter. The default `positive` mode clips negative TKEO estimates to
zero; `absolute` is also available. The output remains in V².

## Stage 5 — adaptive contraction detector

`contraction_detector_stage.py` uses a robust rolling rest baseline (median and
scaled MAD), separate onset/offset thresholds, minimum-on/minimum-off durations,
and a refractory interval. Flexor and extensor have independent states; a hand
emits one onset event when either channel activates.

The first `baseline_seconds` of each active channel are used for rest calibration.
The detector backdates the onset sample to the first above-threshold sample, but
emits the event only after the minimum-on confirmation interval.

## Tests

Run from the repository root:

```bash
python -m unittest discover -s Speed/tests -p "test_pipeline.py" -v
python -m unittest discover -s Speed/tests -p "test_filtering_stage.py" -v
python -m unittest discover -s Speed/tests -p "test_tkeo_stage.py" -v
python -m unittest discover -s Speed/tests -p "test_envelope_stage.py" -v
python -m unittest discover -s Speed/tests -p "test_contraction_detector_stage.py" -v
python -m unittest discover -s Speed/tests -p "test_live_pipeline.py" -v
```

The new stages and live lab must still be validated against actual NVX136 recordings.
The presence of the GUI does not imply the detector is ready for gameplay.
