"""Tests for hybrid FTS5 and semantic retrieval."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.core.database import connect, initialize_database
from backend.ingestion.embeddings import embed_document
from backend.ingestion.service import create_library, ingest_document
from backend.retrieval.hybrid import hybrid_search


class RetrievalEngine:
    def __init__(self, vectors_by_text: dict[str, list[float]], query_vector: list[float]) -> None:
        self.vectors_by_text = vectors_by_text
        self.query_vector = query_vector
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [
            self.vectors_by_text.get(text, self.query_vector)
            for text in texts
        ]


class HybridRetrievalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database_path = self.root / "knowledge.db"
        initialize_database(self.database_path)
        self.library_id = create_library(self.database_path, "Retrieval tests")
        self.keyword_doc = self.root / "keyword.txt"
        self.semantic_doc = self.root / "semantic.txt"
        self.keyword_text = "Quartz calibration procedures are described here."
        self.semantic_text = "Basalt mineral composition and geological formation."
        self.keyword_doc.write_text(self.keyword_text, encoding="utf-8")
        self.semantic_doc.write_text(self.semantic_text, encoding="utf-8")
        self.keyword_ingest = ingest_document(
            self.database_path, self.library_id, self.keyword_doc,
            max_words=100, overlap_words=10,
        )
        self.semantic_ingest = ingest_document(
            self.database_path, self.library_id, self.semantic_doc,
            max_words=100, overlap_words=10,
        )
        self.engine = RetrievalEngine(
            {
                self.keyword_text: [1.0, 0.0],
                self.semantic_text: [0.0, 1.0],
            },
            [0.0, 1.0],
        )
        embed_document(self.database_path, self.keyword_ingest.document_id, self.engine)
        embed_document(self.database_path, self.semantic_ingest.document_id, self.engine)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_semantic_search_finds_passage_without_keyword_overlap(self) -> None:
        results = hybrid_search(
            self.database_path, self.library_id, "igneous rock origins", self.engine
        )
        self.assertGreaterEqual(len(results), 1)
        self.assertEqual(results[0].document_id, self.semantic_ingest.document_id)
        self.assertEqual(results[0].semantic_rank, 1)
        self.assertIsNone(results[0].fts_rank)
        self.assertEqual(results[0].filename, "semantic.txt")
        self.assertEqual(results[0].text, self.semantic_text)

    def test_keyword_and_semantic_rankings_are_combined(self) -> None:
        results = hybrid_search(
            self.database_path, self.library_id, "quartz calibration", self.engine
        )
        by_document = {result.document_id: result for result in results}
        self.assertIn(self.keyword_ingest.document_id, by_document)
        self.assertIn(self.semantic_ingest.document_id, by_document)
        self.assertIsNotNone(by_document[self.keyword_ingest.document_id].fts_rank)
        self.assertIsNotNone(by_document[self.semantic_ingest.document_id].semantic_rank)

    def test_search_returns_source_location_and_relevance_metadata(self) -> None:
        results = hybrid_search(
            self.database_path, self.library_id, "quartz", self.engine
        )
        result = next(item for item in results if item.document_id == self.keyword_ingest.document_id)
        payload = result.to_dict()
        self.assertEqual(payload["path"], str(self.keyword_doc.resolve()))
        self.assertEqual(payload["chunk_index"], 0)
        self.assertGreater(payload["score"], 0)
        self.assertIsInstance(payload["fts_score"], float)

    def test_preferred_source_chunk_is_retained_even_when_semantic_search_prefers_another(self) -> None:
        with connect(self.database_path) as connection:
            preferred_chunk_id = connection.execute(
                "SELECT id FROM chunks WHERE document_id = ?",
                (self.keyword_ingest.document_id,),
            ).fetchone()["id"]

        results = hybrid_search(
            self.database_path,
            self.library_id,
            "igneous rock origins",
            self.engine,
            preferred_chunk_ids=[int(preferred_chunk_id)],
        )
        self.assertEqual(results[0].chunk_id, int(preferred_chunk_id))
        self.assertEqual(results[0].filename, "keyword.txt")

    def test_empty_query_and_unknown_library_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "cannot be empty"):
            hybrid_search(self.database_path, self.library_id, "  ", self.engine)
        with self.assertRaisesRegex(ValueError, "does not exist"):
            hybrid_search(self.database_path, 99999, "query", self.engine)

    def test_dimension_mismatch_is_reported(self) -> None:
        wrong_engine = RetrievalEngine({}, [1.0, 0.0, 0.0])
        with self.assertRaisesRegex(ValueError, "dimensions do not match"):
            hybrid_search(self.database_path, self.library_id, "quartz", wrong_engine)


if __name__ == "__main__":
    unittest.main()
