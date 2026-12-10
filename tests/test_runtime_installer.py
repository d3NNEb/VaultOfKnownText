"""Tests for the pinned llama.cpp runtime acquisition tool."""
from __future__ import annotations

from pathlib import Path
import hashlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts.install_llama_runtime import (
    RuntimeInstallError,
    overlay_cuda_backend,
    overlay_cuda_dlls,
    safe_extract,
    stage_backend,
    verify_matching_server_binaries,
)


class RuntimeInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def make_zip(self, name: str, entries: dict[str, bytes]) -> Path:
        archive = self.root / name
        with zipfile.ZipFile(archive, "w") as bundle:
            for entry_name, content in entries.items():
                bundle.writestr(entry_name, content)
        return archive

    def test_extracts_valid_archive_and_stages_server_directory(self):
        archive = self.make_zip(
            "cpu.zip",
            {
                "build/bin/Release/llama-server.exe": b"exe",
                "build/bin/Release/ggml-cpu.dll": b"backend",
                "build/bin/Release/LICENSE": b"license",
            },
        )
        extracted = self.root / "extracted"
        safe_extract(archive, extracted)
        destination = self.root / "staged"
        executable = stage_backend(extracted, destination)
        self.assertEqual(executable.read_bytes(), b"exe")
        self.assertEqual((destination / "ggml-cpu.dll").read_bytes(), b"backend")
        self.assertEqual((destination / "LICENSE").read_bytes(), b"license")

    def test_rejects_parent_directory_traversal(self):
        archive = self.make_zip("unsafe.zip", {"../outside.txt": b"bad"})
        with self.assertRaisesRegex(RuntimeInstallError, "Unsafe ZIP entry"):
            safe_extract(archive, self.root / "extracted")
        self.assertFalse((self.root.parent / "outside.txt").exists())

    def test_rejects_windows_drive_path(self):
        archive = self.make_zip("drive.zip", {"C:/outside.txt": b"bad"})
        with self.assertRaisesRegex(RuntimeInstallError, "Unsafe ZIP entry"):
            safe_extract(archive, self.root / "extracted")

    def test_rejects_cuda_archive_with_different_server_binary(self):
        cpu_archive = self.make_zip(
            "cpu-server.zip",
            {"bin/llama-server.exe": b"server build A"},
        )
        cuda_archive = self.make_zip(
            "cuda-server.zip",
            {
                "bin/llama-server.exe": b"server build B",
                "bin/ggml-cuda.dll": b"cuda backend",
            },
        )
        cpu_extract = self.root / "cpu-server"
        cuda_extract = self.root / "cuda-server"
        safe_extract(cpu_archive, cpu_extract)
        safe_extract(cuda_archive, cuda_extract)
        with self.assertRaisesRegex(RuntimeInstallError, "different llama-server"):
            verify_matching_server_binaries(cpu_extract, cuda_extract)

    def test_cuda_backend_archive_is_overlaid_on_cpu_server_distribution(self):
        archive = self.make_zip(
            "cuda-backend.zip",
            {"build/bin/Release/ggml-cuda.dll": b"cuda backend"},
        )
        extracted = self.root / "cuda-backend"
        safe_extract(archive, extracted)
        destination = self.root / "cuda-runtime"
        destination.mkdir()
        (destination / "llama-server.exe").write_bytes(b"cpu base server")
        backend = overlay_cuda_backend(extracted, destination)
        self.assertEqual(backend.read_bytes(), b"cuda backend")
        self.assertEqual((destination / "llama-server.exe").read_bytes(), b"cpu base server")

    def test_cuda_overlay_copies_only_expected_runtime_dlls(self):
        archive = self.make_zip(
            "cudart.zip",
            {
                "cudart64_12.dll": b"cudart",
                "cublas64_12.dll": b"cublas",
                "cublasLt64_12.dll": b"cublaslt",
                "unrelated.dll": b"not copied",
            },
        )
        extracted = self.root / "cudart"
        safe_extract(archive, extracted)
        destination = self.root / "cuda"
        destination.mkdir()
        count = overlay_cuda_dlls(extracted, destination)
        self.assertEqual(count, 3)
        self.assertTrue((destination / "cudart64_12.dll").is_file())
        self.assertFalse((destination / "unrelated.dll").exists())

    def test_rejects_cuda_archive_without_expected_runtime_dlls(self):
        archive = self.make_zip("empty.zip", {"unrelated.dll": b"no"})
        extracted = self.root / "empty"
        safe_extract(archive, extracted)
        with self.assertRaisesRegex(RuntimeInstallError, "none of the expected"):
            overlay_cuda_dlls(extracted, self.root / "destination")


    def test_runtime_download_resumes_using_etag_and_reports_progress(self):
        import scripts.install_llama_runtime as installer

        payload = b"complete-runtime-archive"
        prefix = payload[:8]
        suffix = payload[8:]
        cache = self.root / "cache"
        cache.mkdir()
        part = cache / "asset.zip.part"
        part.write_bytes(prefix)
        (cache / "asset.zip.part.json").write_text(
            json.dumps({"url": "https://example.invalid/runtime.zip", "etag": '"stable-etag"'}),
            encoding="utf-8",
        )

        class Response(io.BytesIO):
            status = 206
            headers = {
                "Content-Range": f"bytes {len(prefix)}-{len(payload) - 1}/{len(payload)}",
                "Content-Length": str(len(suffix)),
                "ETag": '"stable-etag"',
            }

            def geturl(self):
                return "https://example.invalid/runtime.zip"

            def getcode(self):
                return self.status

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.close()

        def open_resumed(request, **_kwargs):
            self.assertEqual(request.get_header("Range"), f"bytes={len(prefix)}-")
            self.assertEqual(request.get_header("If-range"), '"stable-etag"')
            return Response(suffix)

        events = []
        asset = {
            "id": "asset",
            "url": "https://example.invalid/runtime.zip",
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        with patch.object(installer, "urlopen", side_effect=open_resumed):
            result = installer.download_verified(asset, cache, progress=events.append)

        self.assertEqual(result.read_bytes(), payload)
        self.assertFalse(part.exists())
        self.assertFalse((cache / "asset.zip.part.json").exists())
        self.assertTrue(events)
        self.assertEqual(events[-1]["bytes_received"], len(payload))
        self.assertEqual(events[-1]["total_bytes"], len(payload))


if __name__ == "__main__":
    unittest.main()
