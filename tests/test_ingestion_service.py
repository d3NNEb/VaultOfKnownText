"""Tests for transactional document ingestion."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.core.database import connect, initialize_database
from backend.ingestion.service import (
    create_library,
    delete_document,
    get_document,
    ingest_document,
)


class IngestionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database_path = self.root / "knowledge.db"
        initialize_database(self.database_path)
        self.library_id = create_library(self.database_path, "Test library")
        self.source = self.root / "manual.txt"
        self.source.write_text(
            "The first paragraph describes the system.\n\n"
            "The second paragraph explains safe operation.",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_ingests_document_and_indexes_chunks_in_fts(self) -> None:
        result = ingest_document(self.database_path, self.library_id, self.source)
        self.assertEqual(result.status, "indexed")
        self.assertGreaterEqual(result.chunk_count, 1)
        document = get_document(self.database_path, result.document_id)
        self.assertEqual(document["filename"], "manual.txt")
        self.assertEqual(document["sha256"], result.sha256)
        self.assertEqual(document["status"], "indexed")
        with connect(self.database_path) as connection:
            found = connection.execute(
                "SELECT COUNT(*) AS count FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("operation",),
            ).fetchone()["count"]
        self.assertGreaterEqual(found, 1)

    def test_reimport_of_unchanged_file_is_skipped(self) -> None:
        first = ingest_document(self.database_path, self.library_id, self.source)
        second = ingest_document(self.database_path, self.library_id, self.source)
        self.assertEqual(second.status, "unchanged")
        self.assertEqual(second.document_id, first.document_id)
        self.assertEqual(second.chunk_count, first.chunk_count)
        with connect(self.database_path) as connection:
            count = connection.execute("SELECT COUNT(*) AS count FROM documents").fetchone()["count"]
            self.assertEqual(count, 1)

    def test_modified_file_replaces_chunks_without_duplicate_document(self) -> None:
        first = ingest_document(self.database_path, self.library_id, self.source)
        self.source.write_text("A completely revised replacement document.", encoding="utf-8")
        second = ingest_document(self.database_path, self.library_id, self.source)
        self.assertEqual(second.status, "indexed")
        self.assertEqual(second.document_id, first.document_id)
        self.assertNotEqual(second.sha256, first.sha256)
        with connect(self.database_path) as connection:
            document_count = connection.execute("SELECT COUNT(*) AS count FROM documents").fetchone()["count"]
            old_search_count = connection.execute(
                "SELECT COUNT(*) AS count FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("operation",),
            ).fetchone()["count"]
            new_search_count = connection.execute(
                "SELECT COUNT(*) AS count FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("revised",),
            ).fetchone()["count"]
        self.assertEqual(document_count, 1)
        self.assertEqual(old_search_count, 0)
        self.assertGreaterEqual(new_search_count, 1)

    def test_delete_removes_document_chunks_and_fts_entries(self) -> None:
        result = ingest_document(self.database_path, self.library_id, self.source)
        self.assertTrue(delete_document(self.database_path, self.library_id, self.source))
        self.assertIsNone(get_document(self.database_path, result.document_id))
        with connect(self.database_path) as connection:
            count = connection.execute(
                "SELECT COUNT(*) AS count FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("operation",),
            ).fetchone()["count"]
        self.assertEqual(count, 0)
        self.assertFalse(delete_document(self.database_path, self.library_id, self.source))

    def test_failed_reindex_rolls_back_and_preserves_previous_version(self) -> None:
        first = ingest_document(self.database_path, self.library_id, self.source)
        old_text = "The first paragraph describes the system."
        self.source.write_text("A new replacement that must not partially commit.", encoding="utf-8")
        with connect(self.database_path) as connection:
            connection.execute("""
                CREATE TRIGGER reject_chunk_insert
                BEFORE INSERT ON chunks
                BEGIN
                    SELECT RAISE(ABORT, 'simulated insert failure');
                END
            """)
        with self.assertRaisesRegex(Exception, "simulated insert failure"):
            ingest_document(self.database_path, self.library_id, self.source)
        document = get_document(self.database_path, first.document_id)
        self.assertEqual(document["sha256"], first.sha256)
        with connect(self.database_path) as connection:
            old_count = connection.execute(
                "SELECT COUNT(*) AS count FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("system",),
            ).fetchone()["count"]
            new_count = connection.execute(
                "SELECT COUNT(*) AS count FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("replacement",),
            ).fetchone()["count"]
        self.assertGreaterEqual(old_count, 1)
        self.assertEqual(new_count, 0)

    def test_missing_library_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "does not exist"):
            ingest_document(self.database_path, 99999, self.source)

    def test_empty_library_name_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "cannot be empty"):
            create_library(self.database_path, "  ")


if __name__ == "__main__":
    unittest.main()
