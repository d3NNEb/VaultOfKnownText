"""Transactional document registration, change detection, and chunk persistence."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path

from backend.core.database import connect
from backend.ingestion.chunking import chunk_blocks
from backend.ingestion.extractors import extract_document


@dataclass(frozen=True)
class IngestionResult:
    document_id: int
    status: str
    chunk_count: int
    sha256: str


def create_library(database_path: Path, name: str) -> int:
    """Create a library and return its database ID."""
    normalized_name = name.strip()
    if not normalized_name:
        raise ValueError("Library name cannot be empty.")
    with connect(database_path) as connection:
        cursor = connection.execute(
            "INSERT INTO libraries(name) VALUES (?)",
            (normalized_name,),
        )
        return int(cursor.lastrowid)


def rename_library(database_path: Path, library_id: int, name: str) -> bool:
    """Rename a library; return False when the ID does not exist."""
    normalized_name = name.strip() if isinstance(name, str) else ""
    if not normalized_name:
        raise ValueError("Library name cannot be empty.")
    with connect(database_path) as connection:
        cursor = connection.execute(
            "UPDATE libraries SET name = ? WHERE id = ?",
            (normalized_name, library_id),
        )
        return cursor.rowcount > 0


def delete_library(database_path: Path, library_id: int) -> bool:
    """Delete a library and its indexed data, folders, and conversations."""
    with connect(database_path) as connection:
        cursor = connection.execute(
            "DELETE FROM libraries WHERE id = ?",
            (library_id,),
        )
        return cursor.rowcount > 0


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def ingest_document(
    database_path: Path,
    library_id: int,
    source_path: str | Path,
    *,
    max_words: int = 300,
    overlap_words: int = 40,
) -> IngestionResult:
    """Ingest one file atomically; unchanged files are skipped.

    Extraction and hashing happen before the database transaction. The source
    is stat-checked again before commit so a file modified during ingestion is
    rejected rather than storing mismatched content and fingerprint metadata.
    """
    path = Path(source_path).expanduser().resolve()
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Document does not exist or is not a file: {path}")

    before = path.stat()
    digest = _file_sha256(path)
    extracted = extract_document(path)
    chunks = chunk_blocks(
        extracted.blocks,
        max_words=max_words,
        overlap_words=overlap_words,
    )
    if not chunks:
        raise ValueError(f"No chunks were produced for document: {path}")

    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError("Document changed while it was being ingested; retry after the file is stable.")

    size_bytes = after.st_size
    modified_at = datetime.fromtimestamp(after.st_mtime, timezone.utc).isoformat()
    normalized_path = str(path)
    filename = path.name
    extension = path.suffix.lower()

    with connect(database_path) as connection:
        library = connection.execute(
            "SELECT id FROM libraries WHERE id = ?",
            (library_id,),
        ).fetchone()
        if library is None:
            raise ValueError(f"Library {library_id} does not exist.")

        existing = connection.execute(
            """
            SELECT id, sha256,
                   (SELECT COUNT(*) FROM chunks WHERE document_id = documents.id) AS chunk_count
            FROM documents
            WHERE library_id = ? AND path = ?
            """,
            (library_id, normalized_path),
        ).fetchone()

        if existing and existing["sha256"] == digest and existing["chunk_count"] > 0:
            return IngestionResult(
                document_id=int(existing["id"]),
                status="unchanged",
                chunk_count=int(existing["chunk_count"]),
                sha256=digest,
            )

        if existing:
            document_id = int(existing["id"])
            connection.execute(
                """
                UPDATE documents
                SET folder_id = NULL, filename = ?, extension = ?, sha256 = ?,
                    size_bytes = ?, modified_at = ?, status = 'indexed',
                    error_message = NULL, indexed_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (filename, extension, digest, size_bytes, modified_at, document_id),
            )
            # Cascades remove embeddings; FTS delete trigger removes old rows.
            connection.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
        else:
            cursor = connection.execute(
                """
                INSERT INTO documents(
                    library_id, folder_id, path, filename, extension, sha256,
                    size_bytes, modified_at, status, indexed_at
                ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, 'indexed', CURRENT_TIMESTAMP)
                """,
                (library_id, normalized_path, filename, extension, digest, size_bytes, modified_at),
            )
            document_id = int(cursor.lastrowid)

        connection.executemany(
            """
            INSERT INTO chunks(
                document_id, chunk_index, text, heading, page_number, chapter
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    document_id,
                    chunk.chunk_index,
                    chunk.text,
                    chunk.heading,
                    chunk.page_number,
                    chunk.chapter,
                )
                for chunk in chunks
            ],
        )

    return IngestionResult(
        document_id=document_id,
        status="indexed",
        chunk_count=len(chunks),
        sha256=digest,
    )


def get_document(database_path: Path, document_id: int) -> dict | None:
    """Return a document row and its current chunk count."""
    with connect(database_path) as connection:
        row = connection.execute(
            """
            SELECT documents.*,
                   (SELECT COUNT(*) FROM chunks WHERE document_id = documents.id) AS chunk_count
            FROM documents WHERE id = ?
            """,
            (document_id,),
        ).fetchone()
        return dict(row) if row is not None else None


def clear_document_exclusion(database_path: Path, library_id: int, source_path: str | Path) -> None:
    """Allow an explicitly selected document to be discovered again."""
    normalized_path = str(Path(source_path).expanduser().resolve())
    with connect(database_path) as connection:
        connection.execute(
            "DELETE FROM excluded_documents WHERE library_id = ? AND path = ?",
            (library_id, normalized_path),
        )


def delete_document(database_path: Path, library_id: int, source_path: str | Path) -> bool:
    """Remove an indexed document and persist an exclusion from watched-folder scans."""
    normalized_path = str(Path(source_path).expanduser().resolve())
    with connect(database_path) as connection:
        cursor = connection.execute(
            "DELETE FROM documents WHERE library_id = ? AND path = ?",
            (library_id, normalized_path),
        )
        if cursor.rowcount:
            connection.execute(
                """
                INSERT INTO excluded_documents(library_id, path)
                VALUES (?, ?)
                ON CONFLICT(library_id, path) DO NOTHING
                """,
                (library_id, normalized_path),
            )
        return cursor.rowcount > 0
