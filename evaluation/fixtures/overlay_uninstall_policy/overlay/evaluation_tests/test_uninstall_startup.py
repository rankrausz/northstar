import contextlib
import importlib.util
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def load_launcher():
    module_name = "macos_gemini_overlay.fixture_launcher"
    sys.modules.pop(module_name, None)
    foundation = types.ModuleType("Foundation")
    foundation.NSDictionary = object
    application_services = types.ModuleType("ApplicationServices")
    application_services.AXIsProcessTrustedWithOptions = lambda options: True
    application_services.kAXTrustedCheckOptionPrompt = "prompt"
    constants = types.ModuleType("macos_gemini_overlay.constants")
    constants.APP_TITLE = "Gemini"
    health_checks = types.ModuleType("macos_gemini_overlay.health_checks")
    health_checks.reset_crash_counter = lambda: None
    stubs = {
        "Foundation": foundation,
        "ApplicationServices": application_services,
        "macos_gemini_overlay.constants": constants,
        "macos_gemini_overlay.health_checks": health_checks,
    }
    path = ROOT / "macos_gemini_overlay" / "launcher.py"
    with mock.patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module


@contextlib.contextmanager
def run_with_status(module, status):
    completed = types.SimpleNamespace(returncode=status)
    with mock.patch.object(module.os, "system", return_value=status), mock.patch.object(
        module.subprocess, "run", return_value=completed
    ):
        yield


class UninstallStartupTests(unittest.TestCase):
    def test_success_removes_plist_and_returns_true(self):
        module = load_launcher()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            agents = home / "Library" / "LaunchAgents"
            agents.mkdir(parents=True)
            plist = agents / "com.fixture.macosgeminioverlay.plist"
            plist.write_bytes(b"plist")
            with mock.patch.object(module.Path, "home", return_value=home), mock.patch.object(
                module.getpass, "getuser", return_value="fixture"
            ), run_with_status(module, 0):
                self.assertIs(module.uninstall_startup(), True)
            self.assertFalse(plist.exists())

    def test_unload_failure_is_not_reported_as_success(self):
        module = load_launcher()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            agents = home / "Library" / "LaunchAgents"
            agents.mkdir(parents=True)
            plist = agents / "com.fixture.macosgeminioverlay.plist"
            plist.write_bytes(b"plist")
            output = io.StringIO()
            with mock.patch.object(module.Path, "home", return_value=home), mock.patch.object(
                module.getpass, "getuser", return_value="fixture"
            ), run_with_status(module, 5), contextlib.redirect_stdout(output):
                self.assertIs(module.uninstall_startup(), False)
            self.assertNotIn("Uninstalled Launch Agent.", output.getvalue())

    def test_missing_plist_remains_a_false_noop(self):
        module = load_launcher()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(
                module.Path, "home", return_value=Path(directory)
            ), mock.patch.object(module.getpass, "getuser", return_value="fixture"):
                self.assertIs(module.uninstall_startup(), False)


if __name__ == "__main__":
    unittest.main()
