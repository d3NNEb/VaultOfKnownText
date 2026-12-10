"""SQLite initialization and schema management."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 4


@contextmanager
def connect(database_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection and always close it when the with-block exits.

    sqlite3.Connection.__exit__ commits or rolls back, but does not close the
    connection. This wrapper provides both transaction handling and guaranteed
    cleanup, which is especially important on Windows where open DB handles
    prevent temporary directories and database files from being deleted.
    """
    connection = sqlite3.connect(database_path, timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(database_path: Path) -> None:
    with connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS schema_info (
                version INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS libraries (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS folders (
                id INTEGER PRIMARY KEY,
                library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
                path TEXT NOT NULL UNIQUE,
                recursive INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY,
                library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
                folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL,
                path TEXT NOT NULL,
                filename TEXT NOT NULL,
                extension TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                modified_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                error_message TEXT,
                indexed_at TEXT,
                UNIQUE(library_id, path)
            );
            CREATE INDEX IF NOT EXISTS idx_documents_sha256 ON documents(sha256);
            CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);

            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY,
                document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                chunk_index INTEGER NOT NULL,
                text TEXT NOT NULL,
                heading TEXT,
                page_number INTEGER,
                chapter TEXT,
                token_count INTEGER,
                UNIQUE(document_id, chunk_index)
            );
            CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);

            CREATE TABLE IF NOT EXISTS embeddings (
                chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
                dimensions INTEGER NOT NULL,
                vector BLOB NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                text, heading, content='chunks', content_rowid='id', tokenize='unicode61'
            );
            CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
                INSERT INTO chunks_fts(rowid, text, heading) VALUES (new.id, new.text, new.heading);
            END;
            CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
                INSERT INTO chunks_fts(chunks_fts, rowid, text, heading)
                VALUES ('delete', old.id, old.text, old.heading);
            END;
            CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
                INSERT INTO chunks_fts(chunks_fts, rowid, text, heading)
                VALUES ('delete', old.id, old.text, old.heading);
                INSERT INTO chunks_fts(rowid, text, heading) VALUES (new.id, new.text, new.heading);
            END;

            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                library_id INTEGER REFERENCES libraries(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK(role IN ('system', 'user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS message_sources (
                message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                relevance REAL,
                source_id TEXT,
                PRIMARY KEY(message_id, chunk_id)
            );
            CREATE TABLE IF NOT EXISTS excluded_documents (
                library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
                path TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(library_id, path)
            );

            CREATE TABLE IF NOT EXISTS index_jobs (
                id INTEGER PRIMARY KEY,
                library_id INTEGER REFERENCES libraries(id) ON DELETE CASCADE,
                document_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT,
                error_message TEXT
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        current = connection.execute("SELECT version FROM schema_info LIMIT 1").fetchone()
        if current is None:
            connection.execute("INSERT INTO schema_info(version) VALUES (?)", (SCHEMA_VERSION,))
        elif current["version"] > SCHEMA_VERSION:
            raise RuntimeError("Database schema is newer than this application supports.")

        conversation_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(conversations)"
            ).fetchall()
        }
        if "library_id" not in conversation_columns:
            connection.execute(
                "ALTER TABLE conversations ADD COLUMN library_id "
                "INTEGER REFERENCES libraries(id) ON DELETE CASCADE"
            )
        library_count = connection.execute(
            "SELECT COUNT(*) AS count FROM libraries"
        ).fetchone()["count"]
        if library_count == 1:
            connection.execute(
                """
                UPDATE conversations
                SET library_id = (SELECT id FROM libraries LIMIT 1)
                WHERE library_id IS NULL
                """
            )
        message_source_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(message_sources)"
            ).fetchall()
        }
        if "source_id" not in message_source_columns:
            connection.execute("ALTER TABLE message_sources ADD COLUMN source_id TEXT")

        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_conversations_library_updated "
            "ON conversations(library_id, updated_at DESC)"
        )
        connection.execute(
            "UPDATE schema_info SET version = ?",
            (SCHEMA_VERSION,),
        )
