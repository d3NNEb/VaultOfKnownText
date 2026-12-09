"""Tests for resumable, checksum-pinned model acquisition."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.download_models import (
    ModelDownloadError,
    _download_one,
    install_models,
    load_model_plan,
)


class FakeResponse:
    def __init__(self, body: bytes, *, status: int = 200, headers: dict | None = None, url: str = "https://cdn.example/model.gguf"):
        self._stream = io.BytesIO(body)
        self.status = status
        self.headers = headers or {}
        self._url = url
        self.closed = False

    def getcode(self):
        return self.status

    def geturl(self):
        return self._url

    def read(self, size=-1):
        return self._stream.read(size)

    def close(self):
        self.closed = True


class InterruptedResponse(FakeResponse):
    def __init__(self, first_chunk: bytes, *, headers: dict):
        super().__init__(first_chunk, headers=headers)
        self._first_read = True

    def read(self, size=-1):
        if self._first_read:
            self._first_read = False
            return super().read(size)
        raise OSError("simulated connection reset")


class ModelDownloaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data_root = self.root / "data"
        self.lock_path = self.root / "lock.json"
        self.manifest_path = self.root / "manifest.json"
        self.payload = b"verified model bytes for tests"
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.model = {
            "id": "answer-default",
            "role": "generation",
            "repository": "test/model",
            "revision": "0123456",
            "file": "answer.gguf",
            "artifact": "models/llm/answer-model.gguf",
            "url": "https://huggingface.co/test/model/resolve/0123456/answer.gguf",
            "sha256": self.digest,
            "license": "Apache-2.0",
        }
        self.write_plan()

    def tearDown(self):
        self.temp.cleanup()

    def write_plan(self, *, artifact: str | None = None):
        model = dict(self.model)
        if artifact is not None:
            model["artifact"] = artifact
        self.lock_path.write_text(json.dumps({"models": [model, {
            **model,
            "id": "embedding-default",
            "role": "embeddings",
            "file": "embedding.gguf",
            "artifact": "models/embedding/embedding-model.gguf",
        }]}), encoding="utf-8")
        self.manifest_path.write_text(json.dumps({"models": [
            {"id": "answer-default", "role": "generation", "artifact": model["artifact"]},
            {"id": "embedding-default", "role": "embeddings", "artifact": "models/embedding/embedding-model.gguf"},
        ]}), encoding="utf-8")

    def response_opener(self, response):
        def opener(request, **kwargs):
            self.last_request = request
            return response
        return opener

    def test_download_verifies_then_atomically_installs_model(self):
        response = FakeResponse(
            self.payload,
            headers={"Content-Length": str(len(self.payload)), "ETag": '"model-v1"'},
        )
        installed = install_models(
            self.lock_path, self.manifest_path, self.data_root,
            only={"answer-default"}, opener=self.response_opener(response), progress=False,
        )
        target = self.data_root / "models/llm/answer-model.gguf"
        self.assertEqual(installed, [target.resolve()])
        self.assertEqual(target.read_bytes(), self.payload)
        self.assertFalse(target.with_name(target.name + ".part").exists())
        self.assertFalse(target.with_name(target.name + ".part.json").exists())
        self.assertTrue(response.closed)

    def test_verified_existing_file_is_not_downloaded_again(self):
        target = self.data_root / "models/llm/answer-model.gguf"
        target.parent.mkdir(parents=True)
        target.write_bytes(self.payload)
        with patch("scripts.download_models.urlopen", side_effect=AssertionError("network must not be used")):
            installed = install_models(
                self.lock_path, self.manifest_path, self.data_root,
                only={"answer-default"}, progress=False,
            )
        self.assertEqual(installed, [target.resolve()])

    def test_resumes_partial_file_using_range_and_if_range(self):
        target = self.data_root / "models/llm/answer-model.gguf"
        target.parent.mkdir(parents=True)
        part = target.with_name(target.name + ".part")
        part.write_bytes(self.payload[:10])
        part.with_name(part.name + ".json").write_text(json.dumps({
            "url": self.model["url"],
            "etag": '"model-v1"',
        }), encoding="utf-8")
        remaining = self.payload[10:]
        response = FakeResponse(
            remaining,
            status=206,
            headers={
                "Content-Range": f"bytes 10-{len(self.payload) - 1}/{len(self.payload)}",
                "Content-Length": str(len(remaining)),
                "ETag": '"model-v1"',
            },
        )
        _download_one({
            **self.model,
            "target": target,
        }, opener=self.response_opener(response), progress=False)
        self.assertEqual(target.read_bytes(), self.payload)
        self.assertEqual(self.last_request.get_header("Range"), "bytes=10-")
        self.assertEqual(self.last_request.get_header("If-range"), '"model-v1"')

    def test_interrupted_download_keeps_partial_and_resumes_on_retry(self):
        target = self.data_root / "models/llm/answer-model.gguf"
        first_chunk = self.payload[:12]
        interrupted = InterruptedResponse(
            first_chunk,
            headers={"Content-Length": str(len(self.payload)), "ETag": '"model-v1"'},
        )
        with self.assertRaisesRegex(ModelDownloadError, "partial data was kept"):
            _download_one({**self.model, "target": target}, opener=self.response_opener(interrupted), progress=False)

        part = target.with_name(target.name + ".part")
        metadata = part.with_name(part.name + ".json")
        self.assertEqual(part.read_bytes(), first_chunk)
        self.assertTrue(metadata.is_file())

        remaining = self.payload[len(first_chunk):]
        resumed = FakeResponse(
            remaining,
            status=206,
            headers={
                "Content-Range": f"bytes {len(first_chunk)}-{len(self.payload) - 1}/{len(self.payload)}",
                "Content-Length": str(len(remaining)),
                "ETag": '"model-v1"',
            },
        )
        _download_one({**self.model, "target": target}, opener=self.response_opener(resumed), progress=False)
        self.assertEqual(target.read_bytes(), self.payload)

    def test_server_ignoring_range_restarts_from_full_response(self):
        target = self.data_root / "models/llm/answer-model.gguf"
        target.parent.mkdir(parents=True)
        part = target.with_name(target.name + ".part")
        part.write_bytes(b"old-partial-data")
        part.with_name(part.name + ".json").write_text(json.dumps({
            "url": self.model["url"], "etag": '"old"',
        }), encoding="utf-8")
        response = FakeResponse(
            self.payload,
            status=200,
            headers={"Content-Length": str(len(self.payload)), "ETag": '"new"'},
        )
        _download_one({**self.model, "target": target}, opener=self.response_opener(response), progress=False)
        self.assertEqual(target.read_bytes(), self.payload)

    def test_checksum_mismatch_discards_partial_and_never_installs(self):
        response = FakeResponse(b"not the pinned model", headers={"Content-Length": "20"})
        target = self.data_root / "models/llm/answer-model.gguf"
        with self.assertRaisesRegex(ModelDownloadError, "SHA-256 mismatch"):
            _download_one({**self.model, "target": target}, opener=self.response_opener(response), progress=False)
        self.assertFalse(target.exists())
        self.assertFalse(target.with_name(target.name + ".part").exists())

    def test_rejects_path_traversal_in_manifest_artifact(self):
        self.write_plan(artifact="../outside.gguf")
        with self.assertRaisesRegex(ModelDownloadError, "Unsafe model artifact path"):
            load_model_plan(self.lock_path, self.manifest_path, self.data_root)

    def test_rejects_lock_manifest_artifact_mismatch(self):
        self.write_plan(artifact="models/elsewhere/model.gguf")
        self.manifest_path.write_text(json.dumps({"models": [
            {"id": "answer-default", "role": "generation", "artifact": "models/llm/answer-model.gguf"},
            {"id": "embedding-default", "role": "embeddings", "artifact": "models/embedding/embedding-model.gguf"},
        ]}), encoding="utf-8")
        with self.assertRaisesRegex(ModelDownloadError, "disagree"):
            load_model_plan(self.lock_path, self.manifest_path, self.data_root)

    def test_rejects_http_model_url(self):
        self.model["url"] = "http://huggingface.co/model"
        self.write_plan()
        with self.assertRaisesRegex(ModelDownloadError, "non-HTTPS"):
            load_model_plan(self.lock_path, self.manifest_path, self.data_root)


if __name__ == "__main__":
    unittest.main()
