import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class VersioningTests(unittest.TestCase):
    def test_numeric_versions_are_ordered(self):
        from standalone_app.versioning import is_newer_release

        cases = (
            ("0.6.0", "v0.6.1", True),
            ("0.6.0", "0.10.0", True),
            ("1.0", "1.0.1", True),
            ("0.6.0", "v0.6.0", False),
            ("0.6.0", "0.5.9", False),
            ("1.0.1", "1.0", False),
        )
        for installed, candidate, expected in cases:
            with self.subTest(installed=installed, candidate=candidate):
                self.assertIs(is_newer_release(installed, candidate), expected)

    def test_malformed_versions_are_not_updates(self):
        from standalone_app.versioning import is_newer_release

        for candidate in ("", "latest", "v", "1.2rc1", "1..2", " 1.2.3"):
            with self.subTest(candidate=candidate):
                self.assertIs(is_newer_release("0.6.0", candidate), False)
        self.assertIs(is_newer_release("broken", "1.0.0"), False)

    def test_standalone_update_check_calls_the_helper(self):
        source_path = ROOT / "standalone_app" / "Snap2LaTeX.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "is_newer_release"
        ]
        self.assertTrue(calls, "standalone update check never calls is_newer_release")
        self.assertTrue(
            any(
                len(call.args) == 2
                and isinstance(call.args[0], ast.Name)
                and call.args[0].id == "VERSION"
                and isinstance(call.args[1], ast.Name)
                and call.args[1].id == "latest_version"
                for call in calls
            ),
            "update check must compare VERSION with latest_version",
        )


if __name__ == "__main__":
    unittest.main()
