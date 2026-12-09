from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import zipfile

from scripts.stage_python_runtime import (
    LOCK_PATH,
    PythonRuntimeError,
    load_lock,
    safe_extract,
)


class PythonRuntimeStagingTests(unittest.TestCase):
    def test_python_runtime_lock_is_pinned_to_official_windows_x64_artifact(self):
        item = load_lock(LOCK_PATH)
        self.assertEqual(item["version"], "3.14.11")
        self.assertEqual(item["architecture"], "win_amd64")
        self.assertTrue(item["url"].startswith("https://www.python.org/"))
        self.assertEqual(len(item["sha256"]), 64)
        self.assertEqual(item["sizeBytes"], 12663876)

    def test_safe_extract_rejects_parent_directory_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "unsafe.zip"
            destination = root / "out"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../outside.txt", "not allowed")

            with self.assertRaises(PythonRuntimeError):
                safe_extract(archive, destination)

            self.assertFalse((root / "outside.txt").exists())


if __name__ == "__main__":
    unittest.main()
