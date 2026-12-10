from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import json
import zipfile
from unittest.mock import patch

from scripts.stage_python_runtime import (
    LOCK_PATH,
    PythonRuntimeError,
    host_python_matches_runtime,
    load_lock,
    safe_extract,
    create_bootstrap_archive,
)


class PythonRuntimeStagingTests(unittest.TestCase):
    def test_python_runtime_lock_is_pinned_to_official_windows_x64_artifact(self):
        item = load_lock(LOCK_PATH)
        self.assertEqual(item["version"], "3.14.11")
        self.assertEqual(item["architecture"], "win_amd64")
        self.assertTrue(item["url"].startswith("https://www.python.org/"))
        self.assertEqual(len(item["sha256"]), 64)
        self.assertEqual(item["sizeBytes"], 12663876)

    def test_host_patch_version_can_stage_pinned_runtime_of_same_minor(self):
        self.assertTrue(host_python_matches_runtime((3, 14, 2), (3, 14, 11)))
        self.assertFalse(host_python_matches_runtime((3, 13, 9), (3, 14, 11)))

    def test_bootstrap_archive_contains_private_interpreter_and_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staged = root / "python"
            (staged / "Lib" / "site-packages" / "sample_dependency").mkdir(parents=True)
            (staged / "python.exe").write_bytes(b"python-runtime")
            (staged / "Lib" / "site-packages" / "sample_dependency" / "__init__.py").write_text(
                "READY = True", encoding="utf-8"
            )
            archive = root / "bootstrap" / "python.zip"
            with patch("scripts.stage_python_runtime.STAGE_DIR", staged), patch(
                "scripts.stage_python_runtime.BOOTSTRAP_DIR", archive.parent
            ), patch("scripts.stage_python_runtime.BOOTSTRAP_ARCHIVE", archive):
                result = create_bootstrap_archive()

            self.assertEqual(result, archive)
            with zipfile.ZipFile(archive) as bundle:
                names = set(bundle.namelist())
            self.assertIn("python/python.exe", names)
            self.assertIn("python/Lib/site-packages/sample_dependency/__init__.py", names)
            lock_path = archive.parent / "bootstrap-lock.json"
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            self.assertEqual(lock["archive"], archive.name)
            self.assertEqual(lock["sizeBytes"], archive.stat().st_size)
            self.assertEqual(len(lock["sha256"]), 64)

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
