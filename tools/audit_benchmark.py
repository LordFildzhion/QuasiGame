"""Compare exact numerical outputs and timings against a saved Git audit snapshot."""
import argparse
import ctypes
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time
import types

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Resonance/mulines"))
sys.dont_write_bytecode = True


def load_source(name, source):
    module = types.ModuleType(name)
    sys.modules[name] = module
    exec(compile(source, name, "exec"), module.__dict__)
    return module


def median_ms(operation, repeats=11):
    operation()
    timings = []
    for _ in range(repeats):
        start = time.perf_counter()
        operation()
        timings.append((time.perf_counter() - start) * 1000)
    return statistics.median(timings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference_ref")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    def reference(path):
        return subprocess.check_output(["git", "show", args.reference_ref + ":" + path], cwd=ROOT, text=True)

    old = load_source("audit_old_emg", reference("Resonance/mulines/emg_interpreter.py"))
    import emg_interpreter as new
    samples = np.random.default_rng(512).normal(0, 1e-6, (5000, 2))
    processors = [module.StreamingEMGFrontEnd(500) for module in (old, new)]

    def run_frontend(processor):
        processor.reset()
        return processor.process(samples)

    outputs = [run_frontend(processor) for processor in processors]
    np.testing.assert_allclose(outputs[0], outputs[1], rtol=1e-12, atol=1e-18)
    frontend_times = [median_ms(lambda p=p: run_frontend(p)) for p in processors]

    old_driver = load_source("audit_old_foreign", reference("Resonance/resonance_foreign_driver.py"))
    new_driver = load_source("audit_new_foreign", (ROOT / "Resonance/resonance_foreign_driver.py").read_text())
    buffer = np.arange(500 * 67, dtype=np.float64).reshape(500, 67)
    pointer = buffer.ctypes.data_as(ctypes.POINTER(ctypes.c_double))
    callbacks, received = [], []
    for module in (old_driver, new_driver):
        driver = module.Driver.__new__(module.Driver)
        driver._callbacks = []
        driver._dataCallback = ctypes.CFUNCTYPE(None, ctypes.POINTER(ctypes.c_double), ctypes.c_uint, ctypes.c_uint, ctypes.c_uint64)
        driver._lib = types.SimpleNamespace(inputDataStream=lambda name, cb: callbacks.append(cb))
        driver.inputDataStream("benchmark", lambda values, timestamp: received.append(values))
    driver_times = []
    for callback in callbacks:
        def operation(cb=callback):
            received.clear()
            cb(pointer, 67, 500, 123)
            return received[-1]
        np.testing.assert_array_equal(operation(), buffer)
        driver_times.append(median_ms(operation))
    report = {
        "reference_ref": args.reference_ref,
        "frontend_5000_samples_ms": {"before": frontend_times[0], "after": frontend_times[1],
                                     "speedup": frontend_times[0] / frontend_times[1],
                                     "max_abs_error": float(np.max(np.abs(outputs[0] - outputs[1])))},
        "foreign_callback_500x67_ms": {"before": driver_times[0], "after": driver_times[1],
                                        "speedup": driver_times[0] / driver_times[1], "exact_values": True},
    }
    serialized = json.dumps(report, indent=2)
    print(serialized)
    if args.output:
        args.output.write_text(serialized + "\n")


if __name__ == "__main__":
    main()
