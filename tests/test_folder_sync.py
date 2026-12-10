"""Tests for watched-folder registration and incremental synchronization."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.core.database import connect, initialize_database
from backend.ingestion.folders import (
    add_watched_folder,
    clear_document_exclusion,
    list_watched_folders,
    remove_watched_folder,
    register_folder_inventory,
    sync_folder,
)
from backend.ingestion.service import create_library, delete_document


class FakeFolderEngine:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def status(self):
        return SimpleNamespace(state="ready", capabilities=("chat", "embeddings"))

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(len(text)), 1.0, 2.0] for text in texts]


class FolderSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database_path = self.root / "knowledge.db"
        initialize_database(self.database_path)
        self.library_id = create_library(self.database_path, "Folder tests")
        self.folder = self.root / "documents"
        self.folder.mkdir()
        self.engine = FakeFolderEngine()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_add_folder_scans_recursively_and_embeds_documents(self) -> None:
        (self.folder / "top.txt").write_text("Top-level document text.", encoding="utf-8")
        nested = self.folder / "nested"
        nested.mkdir()
        (nested / "nested.md").write_text("# Heading\n\nNested document text.", encoding="utf-8")
        (nested / "ignored.exe").write_text("not indexed", encoding="utf-8")

        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)
        result = sync_folder(self.database_path, folder_id, self.engine)

        self.assertEqual(result["discovered"], 2)
        self.assertEqual(result["indexed"], 2)
        self.assertEqual(result["embedded"], 2)
        self.assertEqual(result["errors"], [])
        with connect(self.database_path) as connection:
            rows = connection.execute(
                "SELECT path, folder_id FROM documents ORDER BY filename"
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["folder_id"] == folder_id for row in rows))

    def test_folder_inventory_is_visible_before_content_is_processed(self) -> None:
        (self.folder / "one.txt").write_text("First document.", encoding="utf-8")
        (self.folder / "two.txt").write_text("Second document.", encoding="utf-8")
        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)

        discovered = register_folder_inventory(self.database_path, folder_id)

        self.assertEqual(discovered, 2)
        with connect(self.database_path) as connection:
            rows = connection.execute(
                "SELECT filename, status FROM documents ORDER BY filename"
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["status"] == "queued" for row in rows))

        result = sync_folder(self.database_path, folder_id, self.engine)
        self.assertEqual(result["indexed"], 2)
        with connect(self.database_path) as connection:
            statuses = [
                row["status"] for row in connection.execute(
                    "SELECT status FROM documents ORDER BY filename"
                ).fetchall()
            ]
        self.assertEqual(statuses, ["indexed", "indexed"])

    def test_second_sync_skips_unchanged_files_and_does_not_reembed(self) -> None:
        source = self.folder / "manual.txt"
        source.write_text("A stable document for the folder watcher.", encoding="utf-8")
        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)

        first = sync_folder(self.database_path, folder_id, self.engine)
        call_count = len(self.engine.calls)
        second = sync_folder(self.database_path, folder_id, self.engine)

        self.assertEqual(first["indexed"], 1)
        self.assertEqual(second["unchanged"], 1)
        self.assertEqual(second["embedded"], 0)
        self.assertEqual(len(self.engine.calls), call_count)
        with connect(self.database_path) as connection:
            status = connection.execute(
                "SELECT status FROM documents WHERE path = ?",
                (str(source.resolve()),),
            ).fetchone()["status"]
        self.assertEqual(status, "indexed")

    def test_removed_document_stays_excluded_until_explicitly_readded(self) -> None:
        source = self.folder / "removed.txt"
        source.write_text("This document is explicitly removed.", encoding="utf-8")
        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)
        sync_folder(self.database_path, folder_id, self.engine)

        self.assertTrue(delete_document(self.database_path, self.library_id, source))
        self.assertEqual(register_folder_inventory(self.database_path, folder_id), 0)
        result = sync_folder(self.database_path, folder_id, self.engine)
        self.assertEqual(result["discovered"], 0)
        self.assertEqual(result["indexed"], 0)
        with connect(self.database_path) as connection:
            count = connection.execute("SELECT COUNT(*) AS count FROM documents").fetchone()["count"]
        self.assertEqual(count, 0)

        clear_document_exclusion(self.database_path, self.library_id, source)
        self.assertEqual(register_folder_inventory(self.database_path, folder_id), 1)
        readded = sync_folder(self.database_path, folder_id, self.engine)
        self.assertEqual(readded["indexed"], 1)

    def test_modified_file_is_reindexed_and_reembedded_without_duplicate(self) -> None:
        source = self.folder / "manual.txt"
        source.write_text("Original text for the indexed document.", encoding="utf-8")
        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)
        first = sync_folder(self.database_path, folder_id, self.engine)
        with connect(self.database_path) as connection:
            original_id = connection.execute("SELECT id FROM documents").fetchone()["id"]

        source.write_text("Replacement text with changed content.", encoding="utf-8")
        second = sync_folder(self.database_path, folder_id, self.engine)

        self.assertEqual(second["indexed"], 1)
        self.assertEqual(second["embedded"], 1)
        with connect(self.database_path) as connection:
            rows = connection.execute("SELECT id, sha256 FROM documents").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], original_id)
        self.assertNotEqual(rows[0]["sha256"], "")

    def test_deleted_source_is_removed_from_index(self) -> None:
        source = self.folder / "manual.txt"
        source.write_text("This document will be removed from the folder.", encoding="utf-8")
        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)
        sync_folder(self.database_path, folder_id, self.engine)
        source.unlink()

        result = sync_folder(self.database_path, folder_id, self.engine)
        with connect(self.database_path) as connection:
            count = connection.execute("SELECT COUNT(*) AS count FROM documents").fetchone()["count"]
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(count, 0)

    def test_unavailable_folder_does_not_delete_existing_index(self) -> None:
        source = self.folder / "manual.txt"
        source.write_text("Keep this indexed while the root is unavailable.", encoding="utf-8")
        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)
        sync_folder(self.database_path, folder_id, self.engine)
        self.folder.rename(self.root / "temporarily-moved")

        with self.assertRaises(FileNotFoundError):
            sync_folder(self.database_path, folder_id, self.engine)
        with connect(self.database_path) as connection:
            count = connection.execute("SELECT COUNT(*) AS count FROM documents").fetchone()["count"]
        self.assertEqual(count, 1)

    def test_nonrecursive_folder_only_indexes_top_level(self) -> None:
        (self.folder / "top.txt").write_text("Top level only.", encoding="utf-8")
        nested = self.folder / "nested"
        nested.mkdir()
        (nested / "child.txt").write_text("Nested child.", encoding="utf-8")
        folder_id = add_watched_folder(
            self.database_path, self.library_id, self.folder, recursive=False
        )
        result = sync_folder(self.database_path, folder_id, self.engine)
        self.assertEqual(result["discovered"], 1)
        self.assertEqual(result["indexed"], 1)

    def test_folder_cannot_be_assigned_to_two_libraries(self) -> None:
        other_library = create_library(self.database_path, "Other library")
        add_watched_folder(self.database_path, self.library_id, self.folder)
        with self.assertRaisesRegex(ValueError, "different library"):
            add_watched_folder(self.database_path, other_library, self.folder)

    def test_removing_watch_retains_indexed_documents(self) -> None:
        source = self.folder / "manual.txt"
        source.write_text("Keep this document after removing the watch.", encoding="utf-8")
        folder_id = add_watched_folder(self.database_path, self.library_id, self.folder)
        sync_folder(self.database_path, folder_id, self.engine)

        self.assertTrue(remove_watched_folder(self.database_path, folder_id))
        self.assertEqual(list_watched_folders(self.database_path), [])
        with connect(self.database_path) as connection:
            row = connection.execute("SELECT folder_id FROM documents").fetchone()
        self.assertIsNone(row["folder_id"])


if __name__ == "__main__":
    unittest.main()
