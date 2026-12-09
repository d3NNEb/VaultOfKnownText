"""Tests for deterministic document chunking."""
from __future__ import annotations

import unittest

from backend.ingestion.chunking import chunk_blocks
from backend.ingestion.extractors import ExtractedBlock


class ChunkingTests(unittest.TestCase):
    def test_splits_long_text_with_configured_overlap(self) -> None:
        blocks = [ExtractedBlock("one two three four five six seven eight")]
        chunks = chunk_blocks(blocks, max_words=5, overlap_words=2)
        self.assertEqual([chunk.text for chunk in chunks], [
            "one two three four five",
            "four five six seven eight",
        ])

    def test_combines_paragraphs_with_same_metadata(self) -> None:
        chunks = chunk_blocks([
            ExtractedBlock("first paragraph", heading="Overview"),
            ExtractedBlock("second paragraph", heading="Overview"),
        ], max_words=10, overlap_words=2)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, "first paragraph second paragraph")

    def test_does_not_mix_different_pages_or_headings(self) -> None:
        chunks = chunk_blocks([
            ExtractedBlock("page one", heading="Intro", page_number=1),
            ExtractedBlock("page two", heading="Intro", page_number=2),
            ExtractedBlock("details", heading="Details", page_number=2),
        ], max_words=20, overlap_words=2)
        self.assertEqual(len(chunks), 3)
        self.assertEqual([chunk.page_number for chunk in chunks], [1, 2, 2])
        self.assertEqual([chunk.heading for chunk in chunks], ["Intro", "Intro", "Details"])

    def test_rejects_invalid_chunk_settings(self) -> None:
        with self.assertRaises(ValueError):
            chunk_blocks([ExtractedBlock("text")], max_words=0)
        with self.assertRaises(ValueError):
            chunk_blocks([ExtractedBlock("text")], max_words=5, overlap_words=5)

    def test_empty_blocks_produce_no_chunks(self) -> None:
        self.assertEqual(chunk_blocks([ExtractedBlock("  ")]), ())


if __name__ == "__main__":
    unittest.main()
