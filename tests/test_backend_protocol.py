"""Tests for the backend JSON Lines output contract."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout

from backend.main import emit


class BackendProtocolTests(unittest.TestCase):
    def test_emit_writes_one_valid_json_object_per_physical_line(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            emit({"type": "first", "message": "hello"})
            emit({"type": "second", "message": "world"})

        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["type"], "first")
        self.assertEqual(json.loads(lines[1])["type"], "second")


if __name__ == "__main__":
    unittest.main()
