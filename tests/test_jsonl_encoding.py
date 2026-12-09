"""Regression tests for Unicode-safe JSON Lines output."""
import io
import json
import unittest
from unittest.mock import patch

from backend.main import emit


class JsonlEncodingTests(unittest.TestCase):
    def test_emit_preserves_unicode_without_writing_non_ascii_to_stdout(self):
        original = "The word ﬁ appears in this passage — café."
        stream = io.StringIO()

        with patch("backend.main.sys.stdout", stream):
            emit({"type": "test", "content": original})

        output = stream.getvalue()
        self.assertTrue(output.isascii())
        decoded = json.loads(output)
        self.assertEqual(decoded["content"], original)


if __name__ == "__main__":
    unittest.main()
