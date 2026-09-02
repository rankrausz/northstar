import ast
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TriggerConfigTests(unittest.TestCase):
    def test_valid_trigger_is_returned(self):
        from macos_gemini_overlay.trigger_config import read_trigger

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trigger.json"
            path.write_text(json.dumps({"flags": 8, "key": 49}), encoding="utf-8")
            self.assertEqual(read_trigger(path), {"flags": 8, "key": 49})

    def test_invalid_values_return_none_without_raising(self):
        from macos_gemini_overlay.trigger_config import read_trigger

        values = (
            {"flags": True, "key": 49},
            {"flags": 8, "key": False},
            {"flags": "8", "key": 49},
            {"flags": 8, "key": "49"},
            {"flags": -1, "key": 49},
            {"flags": 8, "key": -1},
            {"flags": 8},
            {"flags": 8, "key": 49, "extra": 1},
            [8, 49],
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trigger.json"
            for value in values:
                with self.subTest(value=value):
                    path.write_text(json.dumps(value), encoding="utf-8")
                    self.assertIsNone(read_trigger(path))
            path.write_text("{broken", encoding="utf-8")
            self.assertIsNone(read_trigger(path))
            self.assertIsNone(read_trigger(Path(directory) / "missing.json"))

    def test_listener_reads_before_updating_default(self):
        source = (ROOT / "macos_gemini_overlay" / "listener.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        load_functions = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "load_custom_launcher_trigger"
        ]
        self.assertEqual(len(load_functions), 1)
        calls = [
            node
            for node in ast.walk(load_functions[0])
            if isinstance(node, ast.Call)
        ]
        self.assertTrue(
            any(
                isinstance(call.func, ast.Name) and call.func.id == "read_trigger"
                for call in calls
            ),
            "listener must validate through read_trigger",
        )
        self.assertTrue(
            any(
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "update"
                for call in calls
            ),
            "valid trigger must still update the runtime default",
        )


if __name__ == "__main__":
    unittest.main()
