"""Tests for embedding generation and SQLite vector persistence."""
from __future__ import annotations

import math
import struct
import tempfile
import unittest
from pathlib import Path

from backend.core.database import connect, initialize_database
from backend.ingestion.embeddings import embed_document, get_embedding_status
from backend.ingestion.service import create_library, ingest_document


class FakeEmbeddingEngine:
    def __init__(self, dimensions: int = 3, fail: bool = False) -> None:
        self.dimensions = dimensions
        self.fail = fail
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("simulated embedding outage")
        return [
            [float(len(text)), *[float(index + 1)] * (self.dimensions - 1)]
            for index, text in enumerate(texts)
        ]


class InvalidEmbeddingEngine:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.vectors


class EmbeddingPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database_path = self.root / "knowledge.db"
        initialize_database(self.database_path)
        self.library_id = create_library(self.database_path, "Embedding tests")
        self.source = self.root / "document.txt"
        self.source.write_text(
            "First passage has enough words to make a useful chunk.\n\n"
            "Second passage contains another group of words for indexing.",
            encoding="utf-8",
        )
        self.ingested = ingest_document(
            self.database_path,
            self.library_id,
            self.source,
            max_words=8,
            overlap_words=2,
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_embeds_chunks_in_batches_and_persists_float32_vectors(self) -> None:
        engine = FakeEmbeddingEngine()
        result = embed_document(
            self.database_path,
            self.ingested.document_id,
            engine,
            batch_size=2,
        )
        self.assertEqual(result.document_id, self.ingested.document_id)
        self.assertEqual(result.embedded_chunks, self.ingested.chunk_count)
        self.assertEqual(result.dimensions, 3)
        self.assertTrue(all(len(call) <= 2 for call in engine.calls))

        with connect(self.database_path) as connection:
            rows = connection.execute(
                """
                SELECT e.dimensions, e.vector
                FROM embeddings e
                JOIN chunks c ON c.id = e.chunk_id
                WHERE c.document_id = ?
                ORDER BY c.chunk_index
                """,
                (self.ingested.document_id,),
            ).fetchall()
        self.assertEqual(len(rows), self.ingested.chunk_count)
        for row in rows:
            self.assertEqual(row["dimensions"], 3)
            self.assertEqual(len(row["vector"]), 3 * 4)
            self.assertEqual(len(struct.unpack("<3f", row["vector"])), 3)

    def test_oversized_chunks_are_rechunked_with_model_tokenizer(self) -> None:
        class TokenizingEngine(FakeEmbeddingEngine):
            def count_tokens(self, text: str) -> int:
                return len(text.split())

        # Force an eight-word initial chunk, then apply a five-token budget.
        source = self.root / "long-document.txt"
        source.write_text("one two three four five six seven eight nine ten eleven twelve", encoding="utf-8")
        ingested = ingest_document(
            self.database_path,
            self.library_id,
            source,
            max_words=12,
            overlap_words=2,
        )
        engine = TokenizingEngine()
        result = embed_document(
            self.database_path,
            ingested.document_id,
            engine,
            batch_size=2,
            max_tokens=5,
            overlap_words=1,
        )
        self.assertGreater(result.embedded_chunks, ingested.chunk_count)
        self.assertEqual(result.embedded_chunks, get_embedding_status(
            self.database_path, ingested.document_id
        )["chunk_count"])
        with connect(self.database_path) as connection:
            rows = connection.execute(
                "SELECT text FROM chunks WHERE document_id = ? ORDER BY chunk_index",
                (ingested.document_id,),
            ).fetchall()
            embedded = connection.execute(
                """
                SELECT COUNT(*) AS count FROM embeddings e
                JOIN chunks c ON c.id = e.chunk_id WHERE c.document_id = ?
                """,
                (ingested.document_id,),
            ).fetchone()["count"]
        self.assertTrue(all(len(row["text"].split()) <= 5 for row in rows))
        self.assertEqual(embedded, len(rows))

    def test_embedding_status_reports_complete_coverage(self) -> None:
        embed_document(self.database_path, self.ingested.document_id, FakeEmbeddingEngine())
        status = get_embedding_status(self.database_path, self.ingested.document_id)
        self.assertTrue(status["complete"])
        self.assertEqual(status["chunk_count"], self.ingested.chunk_count)
        self.assertEqual(status["embedded_count"], self.ingested.chunk_count)
        self.assertEqual(status["dimensions"], 3)

    def test_reembedding_replaces_existing_vectors(self) -> None:
        embed_document(self.database_path, self.ingested.document_id, FakeEmbeddingEngine())
        replacement = FakeEmbeddingEngine(dimensions=4)
        result = embed_document(self.database_path, self.ingested.document_id, replacement)
        self.assertEqual(result.dimensions, 4)
        with connect(self.database_path) as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT e.dimensions
                FROM embeddings e
                JOIN chunks c ON c.id = e.chunk_id
                WHERE c.document_id = ?
                """,
                (self.ingested.document_id,),
            ).fetchall()
        self.assertEqual([row["dimensions"] for row in rows], [4])

    def test_provider_failure_preserves_existing_vectors(self) -> None:
        embed_document(self.database_path, self.ingested.document_id, FakeEmbeddingEngine())
        with connect(self.database_path) as connection:
            before = [
                bytes(row["vector"]) for row in connection.execute(
                    """
                    SELECT e.vector FROM embeddings e
                    JOIN chunks c ON c.id = e.chunk_id
                    WHERE c.document_id = ? ORDER BY c.chunk_index
                    """,
                    (self.ingested.document_id,),
                ).fetchall()
            ]
        with self.assertRaisesRegex(RuntimeError, "simulated embedding outage"):
            embed_document(
                self.database_path,
                self.ingested.document_id,
                FakeEmbeddingEngine(fail=True),
            )
        with connect(self.database_path) as connection:
            after = [
                bytes(row["vector"]) for row in connection.execute(
                    """
                    SELECT e.vector FROM embeddings e
                    JOIN chunks c ON c.id = e.chunk_id
                    WHERE c.document_id = ? ORDER BY c.chunk_index
                    """,
                    (self.ingested.document_id,),
                ).fetchall()
            ]
        self.assertEqual(after, before)

    def test_rejects_invalid_vector_count_and_non_finite_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "different number"):
            embed_document(
                self.database_path,
                self.ingested.document_id,
                InvalidEmbeddingEngine([]),
            )
        with self.assertRaisesRegex(ValueError, "non-finite"):
            embed_document(
                self.database_path,
                self.ingested.document_id,
                InvalidEmbeddingEngine([[math.nan, 0.0, 1.0]] * self.ingested.chunk_count),
            )

    def test_missing_or_empty_document_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "does not exist or has no chunks"):
            get_embedding_status(self.database_path, 99999)
        with self.assertRaisesRegex(ValueError, "no indexed chunks"):
            embed_document(self.database_path, 99999, FakeEmbeddingEngine())


if __name__ == "__main__":
    unittest.main()
