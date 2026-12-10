from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.first_run_setup import setup


class FirstRunSetupTests(unittest.TestCase):
    def test_setup_installs_runtime_models_and_writes_ready_marker_last(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            resources = root / "resources"
            data_root = root / "user-data"
            (resources / "runtime").mkdir(parents=True)
            (resources / "models").mkdir(parents=True)
            (resources / "runtime" / "lock.json").write_text("{}", encoding="utf-8")
            (resources / "models" / "manifest.json").write_text("{}", encoding="utf-8")

            def install_runtime(_lock, output, _cache, progress=None):
                for backend in ("cuda", "cpu"):
                    target = output / backend / "llama-server.exe"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"server")
                if progress:
                    progress({"phase": "runtime_download", "asset_id": "cpu", "bytes_received": 10, "total_bytes": 10})

            def install_models(_lock, _manifest, target_root, **kwargs):
                target = target_root / "models" / "llm" / "answer-model.gguf"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"model")
                callback = kwargs.get("progress_callback")
                if callback:
                    callback({"phase": "model_download", "asset_id": "answer-default", "bytes_received": 5, "total_bytes": 5})
                return [target]

            output = io.StringIO()
            with patch("scripts.first_run_setup.install_llama_runtime", side_effect=install_runtime), patch(
                "scripts.first_run_setup.install_models", side_effect=install_models
            ), contextlib.redirect_stdout(output):
                result = setup(resources, data_root)

            marker_path = data_root / "setup.json"
            self.assertTrue(marker_path.is_file())
            self.assertEqual(json.loads(marker_path.read_text(encoding="utf-8")), result)
            self.assertEqual(result["status"], "ready")
            self.assertTrue((data_root / "runtime" / "cuda" / "llama-server.exe").is_file())
            self.assertTrue((data_root / "runtime" / "cpu" / "llama-server.exe").is_file())
            events = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(events[-1]["phase"], "complete")
            self.assertIn("runtime_download", [event["phase"] for event in events])
            self.assertIn("model_download", [event["phase"] for event in events])


if __name__ == "__main__":
    unittest.main()
