"""Tests for deterministic document chunking."""
from __future__ import annotations

import unittest

from backend.ingestion.chunking import DocumentChunk, chunk_blocks, split_chunk_by_token_limit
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

    def test_token_limit_split_uses_tokenizer_and_preserves_source_metadata(self) -> None:
        chunk = DocumentChunk(
            chunk_index=7,
            text="one two three four five six seven eight nine ten",
            heading="Chapter 2",
            page_number=12,
            chapter="Water",
        )
        pieces = split_chunk_by_token_limit(
            chunk,
            lambda value: len(value.split()),
            max_tokens=5,
            overlap_words=1,
        )
        self.assertEqual([piece.text for piece in pieces], [
            "one two three four five",
            "five six seven eight nine",
            "nine ten",
        ])
        self.assertTrue(all(len(piece.text.split()) <= 5 for piece in pieces))
        self.assertTrue(all(piece.heading == "Chapter 2" for piece in pieces))
        self.assertTrue(all(piece.page_number == 12 for piece in pieces))
        self.assertTrue(all(piece.chapter == "Water" for piece in pieces))

    def test_token_limit_split_rejects_single_oversized_word(self) -> None:
        with self.assertRaisesRegex(ValueError, "single whitespace-delimited word"):
            split_chunk_by_token_limit(
                DocumentChunk(0, "oversized"),
                lambda value: 10,
                max_tokens=5,
            )

    def test_empty_blocks_produce_no_chunks(self) -> None:
        self.assertEqual(chunk_blocks([ExtractedBlock("  ")]), ())


if __name__ == "__main__":
    unittest.main()
