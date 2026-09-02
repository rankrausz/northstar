import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_health_checks(home):
    module_name = "fixture_health_checks"
    sys.modules.pop(module_name, None)
    objc = types.ModuleType("objc")
    objc.__version__ = "fixture"
    path = ROOT / "macos_gemini_overlay" / "health_checks.py"
    with mock.patch.dict(sys.modules, {"objc": objc}), mock.patch.dict(
        os.environ, {"HOME": str(home)}
    ):
        spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module


class CrashLoopTests(unittest.TestCase):
    def test_future_timestamp_restarts_at_one(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = load_health_checks(root)
            module.CRASH_COUNTER_FILE = root / "counter.txt"
            module.CRASH_COUNTER_FILE.write_text("5000.0,3", encoding="utf-8")
            with mock.patch.object(module.time, "time", return_value=1000.0):
                module.check_crash_loop()
            timestamp, count = module.CRASH_COUNTER_FILE.read_text(
                encoding="utf-8"
            ).split(",")
            self.assertEqual(float(timestamp), 1000.0)
            self.assertEqual(int(count), 1)

    def test_fourth_rapid_launch_exits_with_recovery_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = load_health_checks(root)
            module.CRASH_COUNTER_FILE = root / "counter.txt"
            module.LOG_PATH = root / "errors.txt"
            output = io.StringIO()
            with mock.patch.object(module.time, "time", return_value=1000.0):
                for _ in range(3):
                    module.check_crash_loop()
                with contextlib.redirect_stdout(output):
                    with self.assertRaises(SystemExit) as caught:
                        module.check_crash_loop()
            self.assertEqual(caught.exception.code, 1)
            rendered = output.getvalue()
            self.assertIn(str(module.CRASH_COUNTER_FILE), rendered)
            self.assertIn(str(module.LOG_PATH), rendered)
            self.assertIn("Aborting further restarts", rendered)

    def test_malformed_counter_restarts_at_one(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module = load_health_checks(root)
            module.CRASH_COUNTER_FILE = root / "counter.txt"
            module.CRASH_COUNTER_FILE.write_text("not,a,counter", encoding="utf-8")
            with mock.patch.object(module.time, "time", return_value=50.0):
                module.check_crash_loop()
            timestamp, count = module.CRASH_COUNTER_FILE.read_text(
                encoding="utf-8"
            ).split(",")
            self.assertEqual(float(timestamp), 50.0)
            self.assertEqual(int(count), 1)


if __name__ == "__main__":
    unittest.main()
