# SPEED realtime EMG controls

## Launch

Run `Resonance/SPEED.bat`. It starts the PyQt5 control window and SPEED.exe. The GUI and processor exchange JSON files in `Resonance/params`; the processing loop polls the runtime-control file and applies accepted settings between input blocks.

The GUI is launched with the bundled Python interpreter. Keep its diagnostic console open while testing so startup errors remain visible.

## Persistent settings

- `params/speed_configurator.json` is the single source of truth for SPEED's persistent filter, wrist-channel and diagnostic-output settings.
- The GUI writes accepted user selections back to this file and sends the same values to the running processor.
- `params/speed_two_hands.json` belongs to the Resonance service configuration (Python engine, code bootstrap and input stream). It is not a filter configuration file.
- `params/speed_runtime_control.json` is a generated GUI-to-processor command file.
- `params/speed_runtime_status.json` is generated processor status for the GUI.
- Runtime control/status files are local runtime artifacts and should not be committed.

## Live controls

- Band-pass low/high cutoff, notch frequency/Q, filter order, energy window, attack and release can be changed while SPEED is running.
- TKEO can be enabled or disabled live. Changing the filter resets filter/envelope state. It does not automatically restart the event detector's quiet calibration.
- **Перекалибровать детектор** resets the event detector's quiet/noise calibration and interpreter rolling state. It does not create a new MVC baseline file.
- Wrist channel numbers are one-based; zero means not assigned. The current implementation selects these channels for monitoring but does not use them as an adaptive artifact-reference input.

## Resonance diagnostic output

SPEED publishes three outputs:

- `left_contraction_event` — left-hand event strength for the game.
- `right_contraction_event` — right-hand event strength for the game.
- `emg_debug_signal` — two-channel diagnostic stream (channel 1 = left, channel 2 = right).

The GUI's **Диагностический выход Resonance** selector changes only `emg_debug_signal`; the two game outputs and game bridge events remain unchanged. In Resonance, select the `emg_debug_signal` output and open its graph/oscilloscope view. The stream is continuous and time-aligned to the input timestamps.

Diagnostic stages:

- **pulses** — the current contraction-detector output (default interpreter output).
- **cardiac_cancelled** — the finger channels after optional adaptive wrist-reference cancellation and before the EMG filter.
- **filtered** — after the Butterworth band-pass and optional notch filter, before TKEO and envelope extraction.
- **tkeo** — the TKEO energy stage when TKEO is enabled. When TKEO is disabled, this stage is the squared filtered signal used by the envelope calculation.
- **envelope** — after moving energy averaging, RMS conversion and attack/release smoothing.

The filtered and TKEO streams are in signal/energy units rather than normalized game-control units. Their amplitude scales therefore differ from the pulse and envelope outputs. The GUI's selector is applied by the running processor after the next control-file poll.

## TKEO notes

The streaming operator uses the causal, one-sample-delayed form

`psi[x[n-1]] = x[n-1]^2 - x[n-2] * x[n]`.

It is applied after the existing Butterworth band-pass and optional notch filter. TKEO is an EMG energy operator, **not a dedicated heartbeat/artifact remover**. It can accentuate transient energy from both muscle activity and artifacts. Do not assume it removes cardiac contamination.

## Limitations

The diagnostic stream is made available as a Resonance output; the GUI does not force Resonance to open a graph automatically. The user selects `emg_debug_signal` in Resonance's output/graph interface.

The GUI can enable adaptive normalized-LMS subtraction of a same-side wrist reference from each active finger channel. Configure a distinct wrist channel for every active hand before enabling it. The canceller uses a short adaptive FIR reference model; its output is available as the `cardiac_cancelled` diagnostic stage. It is an experimental artifact-reduction option: if the wrist reference is not correlated with the cardiac contamination, it will not remove that contamination, and correlated muscle activity can also be attenuated. Compare recordings with the toggle OFF and ON before using it for control.

The contraction detector estimates its rest threshold from the 95th percentile and a robust median/MAD estimate during quiet calibration, rather than using the single largest calibration sample. It uses a lower release threshold for hysteresis. A contraction event is still published after the signal has stayed below the release threshold for `signal_timeout`; the default is 300 ms, so the event is emitted after the contraction ends rather than at its onset. Keep the muscles relaxed during calibration.
