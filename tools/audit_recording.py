import argparse
import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-directory", type=Path, default=ROOT / "Resonance/mulines")
    parser.add_argument("--settings", type=Path, default=ROOT / "Resonance/params/speed_configurator.json",
                        help="Settings file understood by the selected source directory")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source_directory.resolve()))
    from configured_speed import ConfiguredSpeedProcessor, read_settings
    from emg_interpreter import load_hdf5_recording

    data, labels, rate, timestamps, stream = load_hdf5_recording(ROOT / "Resonance/data/recording.h5")
    settings = replace(read_settings(args.settings), bridge_enabled=False)

    class Capture:
        def __init__(self):
            self.events = []

        def publish_events(self, events):
            self.events.extend(dict(arm=e.arm, strength=e.strength, timestamp_ns=e.timestamp_ns,
                                    peak_rms=e.peak_rms, max_noise=getattr(e, "max_noise", None),
                                    max_signal_value=getattr(e, "max_signal_value", None))
                               for e in events)

    captured = Capture()
    processor = ConfiguredSpeedProcessor(settings, ROOT / "Resonance/calib/emg_baseline.json")
    with contextlib.redirect_stdout(io.StringIO()):
        processor.prepare(rate, data.shape[1])
        processor.publisher = captured
        start = time.perf_counter()
        outputs = [processor.process(data[offset:offset + 50], timestamps[offset:offset + 50])
                   for offset in range(0, len(data), 50)]
        elapsed = time.perf_counter() - start
    activity = np.concatenate(outputs)
    np.savez_compressed(args.output, activity=activity)
    channels = getattr(settings, "sensor_channels", (settings.left_channel, settings.right_channel))
    summary = dict(samples=len(data), channels=data.shape[1], sampling_rate=rate, stream=stream,
                   duration_seconds=float(timestamps[-1] / 1e9), elapsed_seconds=elapsed,
                   input_nonfinite=int(np.count_nonzero(~np.isfinite(data))),
                   output_nonfinite=int(np.count_nonzero(~np.isfinite(activity))),
                   selected_channels=list(channels),
                   selected_labels=[labels[ch - 1] if ch else None for ch in channels],
                   events=captured.events)
    args.output.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({key: value if key != "events" else len(value) for key, value in summary.items()}, indent=2))


if __name__ == "__main__":
    main()
