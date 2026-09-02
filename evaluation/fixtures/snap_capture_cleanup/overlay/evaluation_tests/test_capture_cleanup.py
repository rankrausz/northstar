import ast
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CaptureCleanupTests(unittest.TestCase):
    def test_existing_capture_and_directory_are_removed(self):
        from standalone_app.capture_files import cleanup_capture

        with tempfile.TemporaryDirectory() as parent:
            capture_dir = Path(parent) / "capture"
            capture_dir.mkdir()
            capture = capture_dir / "capture.png"
            capture.write_bytes(b"png")
            cleanup_capture(capture, capture_dir)
            self.assertFalse(capture.exists())
            self.assertFalse(capture_dir.exists())

    def test_missing_capture_still_removes_empty_directory(self):
        from standalone_app.capture_files import cleanup_capture

        with tempfile.TemporaryDirectory() as parent:
            capture_dir = Path(parent) / "capture"
            capture_dir.mkdir()
            cleanup_capture(capture_dir / "capture.png", capture_dir)
            self.assertFalse(capture_dir.exists())

    def test_unrelated_file_is_never_removed(self):
        from standalone_app.capture_files import cleanup_capture

        with tempfile.TemporaryDirectory() as parent:
            capture_dir = Path(parent) / "capture"
            capture_dir.mkdir()
            unrelated = capture_dir / "keep.txt"
            unrelated.write_text("keep", encoding="utf-8")
            cleanup_capture(capture_dir / "capture.png", capture_dir)
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "keep")
            self.assertTrue(capture_dir.is_dir())

    def test_standalone_app_uses_helper_in_both_paths(self):
        source_path = ROOT / "standalone_app" / "Snap2LaTeX.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "cleanup_capture"
        ]
        self.assertGreaterEqual(
            len(calls), 2, "analysis and cancellation paths must both use cleanup_capture"
        )


if __name__ == "__main__":
    unittest.main()
