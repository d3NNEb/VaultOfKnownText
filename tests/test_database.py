"""Smoke tests for the local SQLite schema."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.core.database import connect, initialize_database


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "knowledge.db"
        initialize_database(self.database_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_schema_initializes_and_records_version(self) -> None:
        with connect(self.database_path) as connection:
            version = connection.execute(
                "SELECT version FROM schema_info"
            ).fetchone()["version"]
            self.assertEqual(version, 3)

    def test_schema_v1_migrates_conversations_to_library_scoping(self) -> None:
        legacy_path = Path(self.temp_dir.name) / "legacy.db"
        connection = sqlite3.connect(legacy_path)
        connection.executescript(
            """
            CREATE TABLE schema_info(version INTEGER NOT NULL);
            INSERT INTO schema_info(version) VALUES (1);
            CREATE TABLE libraries (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO libraries(name) VALUES ('Legacy library');
            CREATE TABLE message_sources (
                message_id TEXT NOT NULL,
                chunk_id INTEGER NOT NULL,
                relevance REAL,
                PRIMARY KEY(message_id, chunk_id)
            );
            CREATE TABLE conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO conversations(id, title) VALUES ('legacy-conversation', 'Old chat');
            """
        )
        connection.close()

        initialize_database(legacy_path)

        with connect(legacy_path) as migrated:
            version = migrated.execute(
                "SELECT version FROM schema_info"
            ).fetchone()["version"]
            columns = {
                row["name"] for row in migrated.execute(
                    "PRAGMA table_info(conversations)"
                ).fetchall()
            }
            self.assertEqual(version, 2)
            self.assertIn("library_id", columns)
            message_source_columns = {
                row["name"] for row in migrated.execute(
                    "PRAGMA table_info(message_sources)"
                ).fetchall()
            }
            self.assertIn("source_id", message_source_columns)
            legacy = migrated.execute(
                "SELECT library_id FROM conversations WHERE id = ?",
                ("legacy-conversation",),
            ).fetchone()
            self.assertEqual(legacy["library_id"], 1)

    def test_chunk_insert_is_searchable_through_fts(self) -> None:
        with connect(self.database_path) as connection:
            library_id = connection.execute(
                "INSERT INTO libraries(name) VALUES (?)", ("Test library",)
            ).lastrowid
            document_id = connection.execute(
                """
                INSERT INTO documents(
                    library_id, path, filename, extension, sha256,
                    size_bytes, modified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (library_id, "manual.pdf", "manual.pdf", ".pdf", "abc", 10, "now"),
            ).lastrowid
            connection.execute(
                "INSERT INTO chunks(document_id, chunk_index, text, heading) VALUES (?, ?, ?, ?)",
                (document_id, 0, "The maximum operating temperature is 80 degrees.", "Specifications"),
            )
            rows = connection.execute(
                "SELECT text FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("temperature",),
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertIn("80 degrees", rows[0]["text"])

    def test_document_delete_removes_chunks_and_search_entries(self) -> None:
        with connect(self.database_path) as connection:
            library_id = connection.execute(
                "INSERT INTO libraries(name) VALUES (?)", ("Test library",)
            ).lastrowid
            document_id = connection.execute(
                """
                INSERT INTO documents(
                    library_id, path, filename, extension, sha256,
                    size_bytes, modified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (library_id, "manual.pdf", "manual.pdf", ".pdf", "abc", 10, "now"),
            ).lastrowid
            connection.execute(
                "INSERT INTO chunks(document_id, chunk_index, text) VALUES (?, ?, ?)",
                (document_id, 0, "Unique searchable phrase"),
            )
            connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            count = connection.execute(
                "SELECT COUNT(*) AS count FROM chunks_fts WHERE chunks_fts MATCH ?",
                ("searchable",),
            ).fetchone()["count"]
            self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
