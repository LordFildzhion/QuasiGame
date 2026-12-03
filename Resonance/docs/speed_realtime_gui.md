# SPEED realtime EMG controls

## Launch

Run `Resonance/SPEED.bat`. It starts the separate Tkinter control window and then starts SPEED.exe. The GUI and processor exchange small JSON files in `Resonance/params`; the SPEED processing loop polls the control file and applies accepted filter changes between blocks.

The GUI requires the bundled Python interpreter to include Tkinter. If the window does not open, verify that `Resonance/python/pythonw.exe` or `python.exe` exists and that Tkinter is included in that Python distribution.

## Live controls

- Band-pass low/high cutoff, notch frequency/Q, filter order, energy window, attack and release are applied without restarting SPEED.
- TKEO can be enabled or disabled live. Changing the filter resets filter/envelope state; it does not automatically restart the event detector's quiet calibration.
- **Перекалибровать детектор** resets the event detector's quiet/noise calibration and the interpreter's rolling state. It does not create a new MVC baseline file.
- Wrist channel numbers are one-based; zero means not assigned. The current implementation selects these channels for monitoring and reports their raw values. They are not yet used as an adaptive artifact-reference input to subtract cardiac contamination.

## TKEO notes

The streaming operator uses the causal, one-sample-delayed form

`psi[x[n-1]] = x[n-1]^2 - x[n-2] * x[n]`.

It is applied after the existing Butterworth band-pass and optional notch filter, then smoothed as a non-negative energy envelope. The original filter remains in place and TKEO is optional so recordings can be compared with it enabled and disabled.

TKEO is an EMG energy operator, **not a dedicated heartbeat/artifact remover**. It can accentuate transient energy from both muscle activity and artifacts. Do not assume it removes cardiac contamination. Compare raw finger and wrist recordings, filtered envelopes, and TKEO-on/off trials before choosing production defaults. A wrist-reference adaptive canceller would require validating that the wrist channel actually contains a correlated artifact without subtracting useful muscle activity.

## Runtime files

- `speed_configurator.json`: persistent defaults loaded at startup.
- `speed_runtime_control.json`: GUI-to-processor live commands.
- `speed_runtime_status.json`: latest values shown in the GUI.

Runtime control/status files are generated locally and are not intended as source-controlled configuration.
