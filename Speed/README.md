# SPEED — standalone EMG module

SPEED is independent from the Resonance installation.

- `Speed/`: EMG algorithms, settings, GUI, diagnostics and event detection.
- `Resonance/`: acquisition, Resonance Python Engine bootstrap and thin Resonance adapter.
- `Bridge/`: game transport.

Launch with `Resonance/SPEED.bat`. Persistent processing settings live in `Speed/config/speed_configurator.json`; generated GUI/runtime files live in `Speed/params/`. The Resonance service profile remains `Resonance/params/speed_two_hands.json`, and the existing calibration recording remains in `Resonance/calib/`.

This is a structural separation only. Existing signal processing is preserved for now so we can verify the move independently before redesigning the pipeline. Next we will replace the legacy channel/hand model and implement each processing stage as a separately testable component.
