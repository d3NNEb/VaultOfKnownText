"""Tests for conversation retrieval and library lifecycle operations."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.answering.conversations import delete_conversation, get_conversation, list_conversations
from backend.core.database import connect, initialize_database
from backend.ingestion.service import (
    create_library,
    delete_library,
    ingest_document,
    rename_library,
)


class ConversationAndLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database = self.root / "knowledge.db"
        initialize_database(self.database)
        self.library_id = create_library(self.database, "Original library")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_library_can_be_renamed(self) -> None:
        self.assertTrue(rename_library(self.database, self.library_id, "Research archive"))
        with connect(self.database) as connection:
            name = connection.execute(
                "SELECT name FROM libraries WHERE id = ?", (self.library_id,)
            ).fetchone()["name"]
        self.assertEqual(name, "Research archive")

    def test_rename_rejects_empty_name(self) -> None:
        with self.assertRaisesRegex(ValueError, "cannot be empty"):
            rename_library(self.database, self.library_id, "  ")

    def test_conversation_list_and_get_include_cited_source_details(self) -> None:
        source = self.root / "reference.txt"
        source.write_text("The reference document contains a verifiable fact.", encoding="utf-8")
        document = ingest_document(self.database, self.library_id, source)
        with connect(self.database) as connection:
            chunk_id = connection.execute(
                "SELECT id FROM chunks WHERE document_id = ?", (document.document_id,)
            ).fetchone()["id"]
            connection.execute(
                "INSERT INTO conversations(id, library_id, title) VALUES (?, ?, ?)",
                ("conversation-1", self.library_id, "Reference question"),
            )
            connection.execute(
                "INSERT INTO messages(id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
                ("message-1", "conversation-1", "user", "What does the document say?"),
            )
            connection.execute(
                "INSERT INTO messages(id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
                ("message-2", "conversation-1", "assistant", "It states a verifiable fact. [S1]"),
            )
            connection.execute(
                "INSERT INTO message_sources(message_id, chunk_id, relevance, source_id) VALUES (?, ?, ?, ?)",
                ("message-2", chunk_id, 0.75, "S1"),
            )

        listed = list_conversations(self.database, self.library_id)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["message_count"], 2)

        loaded = get_conversation(self.database, self.library_id, "conversation-1")
        self.assertIsNotNone(loaded)
        self.assertEqual(len(loaded["messages"]), 2)
        self.assertEqual(loaded["messages"][1]["sources"][0]["filename"], "reference.txt")
        self.assertEqual(loaded["messages"][1]["sources"][0]["source_id"], "S1")
        self.assertIn("verifiable fact", loaded["messages"][1]["sources"][0]["excerpt"])
        self.assertIsNone(get_conversation(self.database, self.library_id + 999, "conversation-1"))

    def test_delete_conversation_is_library_scoped_and_preserves_documents(self) -> None:
        source = self.root / "keep-indexed.txt"
        source.write_text("This indexed document must remain.", encoding="utf-8")
        document = ingest_document(self.database, self.library_id, source)
        with connect(self.database) as connection:
            chunk_id = connection.execute(
                "SELECT id FROM chunks WHERE document_id = ?", (document.document_id,)
            ).fetchone()["id"]
            connection.execute(
                "INSERT INTO conversations(id, library_id, title) VALUES (?, ?, ?)",
                ("conversation-remove", self.library_id, "Conversation to remove"),
            )
            connection.execute(
                "INSERT INTO messages(id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
                ("message-remove", "conversation-remove", "assistant", "An answer [S1]"),
            )
            connection.execute(
                "INSERT INTO message_sources(message_id, chunk_id, relevance) VALUES (?, ?, ?)",
                ("message-remove", chunk_id, 0.8),
            )

        self.assertFalse(delete_conversation(
            self.database, self.library_id + 1, "conversation-remove"
        ))
        self.assertTrue(delete_conversation(
            self.database, self.library_id, "conversation-remove"
        ))
        self.assertFalse(delete_conversation(
            self.database, self.library_id, "conversation-remove"
        ))
        self.assertTrue(source.exists())
        with connect(self.database) as connection:
            self.assertIsNotNone(connection.execute(
                "SELECT id FROM documents WHERE id = ?", (document.document_id,)
            ).fetchone())
            self.assertIsNotNone(connection.execute(
                "SELECT id FROM chunks WHERE id = ?", (chunk_id,)
            ).fetchone())
            self.assertIsNone(connection.execute(
                "SELECT id FROM conversations WHERE id = ?", ("conversation-remove",)
            ).fetchone())
            self.assertIsNone(connection.execute(
                "SELECT id FROM messages WHERE id = ?", ("message-remove",)
            ).fetchone())
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) AS count FROM message_sources"
            ).fetchone()["count"], 0)

    def test_delete_library_cascades_index_and_conversation_data_but_not_source_files(self) -> None:
        source = self.root / "keep-this-file.txt"
        source.write_text("This original file must remain on disk.", encoding="utf-8")
        document = ingest_document(self.database, self.library_id, source)
        with connect(self.database) as connection:
            connection.execute(
                "INSERT INTO conversations(id, library_id, title) VALUES (?, ?, ?)",
                ("conversation-delete", self.library_id, "Delete test"),
            )
            connection.execute(
                "INSERT INTO messages(id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
                ("message-delete", "conversation-delete", "user", "A question"),
            )

        self.assertTrue(delete_library(self.database, self.library_id))
        self.assertTrue(source.exists())
        with connect(self.database) as connection:
            self.assertIsNone(connection.execute(
                "SELECT id FROM libraries WHERE id = ?", (self.library_id,)
            ).fetchone())
            self.assertIsNone(connection.execute(
                "SELECT id FROM documents WHERE id = ?", (document.document_id,)
            ).fetchone())
            self.assertIsNone(connection.execute(
                "SELECT id FROM conversations WHERE id = ?", ("conversation-delete",)
            ).fetchone())
            self.assertIsNone(connection.execute(
                "SELECT id FROM messages WHERE id = ?", ("message-delete",)
            ).fetchone())


if __name__ == "__main__":
    unittest.main()
