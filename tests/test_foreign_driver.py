"""ABI wrapper tests using owned ctypes buffers; no physical device is simulated."""
import ctypes
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("audit_foreign_driver", ROOT / "Resonance/resonance_foreign_driver.py")
driver_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver_module)


class Function:
    def __init__(self):
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return 1


class Library:
    def __getattr__(self, name):
        value = Function()
        setattr(self, name, value)
        return value


class ForeignDriverTests(unittest.TestCase):
    def test_windows_dll_search_path_accepts_env_bat_path_list(self):
        library = Library()
        with patch.object(driver_module.platform, "system", return_value="Windows"), \
             patch.dict(driver_module.os.environ, {"RESONANCE_PATH": "C:/Resonance/bin;C:/Resonance/qt/bin"}), \
             patch.object(driver_module.os, "add_dll_directory", create=True) as add_path, \
             patch.object(driver_module.os.path, "isdir", return_value=True), \
             patch.object(driver_module.ctypes, "CDLL", return_value=library) as load:
            driver = driver_module.Driver("test")
        self.assertEqual(add_path.call_args_list[0].args, ("C:/Resonance/bin",))
        self.assertEqual(load.call_args.args, (driver_module.os.path.join("C:/Resonance/bin", "ResonanceForeignDriver.dll"),))
        self.assertTrue(driver._dll_directories)

    def test_callback_preserves_shape_values_and_owns_memory(self):
        library = Library()
        with patch.object(driver_module.platform, "system", return_value="Linux"), \
             patch.object(driver_module.ctypes, "CDLL", return_value=library):
            driver = driver_module.Driver("test")
        received = []
        driver.inputDataStream("data", lambda data, timestamp: received.append((data, timestamp)))
        callback = library.inputDataStream.calls[0][1]
        samples = np.arange(24, dtype=np.float64).reshape(6, 4)
        callback(samples.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), 4, 6, 123)
        np.testing.assert_array_equal(received[0][0], samples)
        samples[:] = -1
        self.assertEqual(received[0][1], 123)
        self.assertEqual(received[0][0][0, 0], 0)

    def test_empty_callback_accepts_null_buffer(self):
        library = Library()
        with patch.object(driver_module.platform, "system", return_value="Linux"), \
             patch.object(driver_module.ctypes, "CDLL", return_value=library):
            driver = driver_module.Driver("test")
        received = []
        driver.inputDataStream("data", lambda data, timestamp: received.append(data))
        callback = library.inputDataStream.calls[0][1]
        callback(ctypes.POINTER(ctypes.c_double)(), 4, 0, 123)
        self.assertEqual(received[0].shape, (0, 4))


if __name__ == "__main__":
    unittest.main()
