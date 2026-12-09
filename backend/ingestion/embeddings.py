"""Local embedding generation and transactional vector persistence."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import struct

from backend.core.database import connect
from backend.engines.base import InferenceEngine


@dataclass(frozen=True)
class EmbeddingResult:
    document_id: int
    embedded_chunks: int
    dimensions: int


def embed_document(
    database_path: Path,
    document_id: int,
    engine: InferenceEngine,
    *,
    batch_size: int = 32,
) -> EmbeddingResult:
    """Generate vectors outside the DB transaction, then replace them atomically."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    with connect(database_path) as connection:
        rows = connection.execute(
            """
            SELECT c.id, c.text
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.document_id = ?
            ORDER BY c.chunk_index
            """,
            (document_id,),
        ).fetchall()

    if not rows:
        raise ValueError(f"Document {document_id} has no indexed chunks.")

    chunk_ids = [int(row["id"]) for row in rows]
    texts = [str(row["text"]) for row in rows]
    vectors: list[list[float]] = []
    dimensions: int | None = None

    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        batch_vectors = engine.embed(batch)
        if not isinstance(batch_vectors, list) or len(batch_vectors) != len(batch):
            raise ValueError("Embedding provider returned a different number of vectors than inputs.")
        for vector in batch_vectors:
            if not isinstance(vector, list) or not vector:
                raise ValueError("Embedding provider returned an empty or invalid vector.")
            converted = [float(value) for value in vector]
            if not all(math.isfinite(value) for value in converted):
                raise ValueError("Embedding provider returned a non-finite vector value.")
            if dimensions is None:
                dimensions = len(converted)
            elif len(converted) != dimensions:
                raise ValueError("Embedding provider returned inconsistent vector dimensions.")
            vectors.append(converted)

    assert dimensions is not None
    packed_vectors = [
        struct.pack(f"<{dimensions}f", *vector)
        for vector in vectors
    ]

    with connect(database_path) as connection:
        current_rows = connection.execute(
            """
            SELECT c.id, c.text
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.document_id = ?
            ORDER BY c.chunk_index
            """,
            (document_id,),
        ).fetchall()
        current_ids = [int(row["id"]) for row in current_rows]
        current_texts = [str(row["text"]) for row in current_rows]
        if current_ids != chunk_ids or current_texts != texts:
            raise RuntimeError("Document chunks changed during embedding; retry the operation.")

        connection.execute(
            """
            DELETE FROM embeddings
            WHERE chunk_id IN (SELECT id FROM chunks WHERE document_id = ?)
            """,
            (document_id,),
        )
        connection.executemany(
            "INSERT INTO embeddings(chunk_id, dimensions, vector) VALUES (?, ?, ?)",
            [
                (chunk_id, dimensions, vector_blob)
                for chunk_id, vector_blob in zip(chunk_ids, packed_vectors, strict=True)
            ],
        )

    return EmbeddingResult(
        document_id=document_id,
        embedded_chunks=len(chunk_ids),
        dimensions=dimensions,
    )


def get_embedding_status(database_path: Path, document_id: int) -> dict:
    """Report indexed chunk and embedding coverage for one document."""
    with connect(database_path) as connection:
        row = connection.execute(
            """
            SELECT
                COUNT(c.id) AS chunk_count,
                COUNT(e.chunk_id) AS embedded_count,
                MIN(e.dimensions) AS min_dimensions,
                MAX(e.dimensions) AS max_dimensions
            FROM documents d
            LEFT JOIN chunks c ON c.document_id = d.id
            LEFT JOIN embeddings e ON e.chunk_id = c.id
            WHERE d.id = ?
            """,
            (document_id,),
        ).fetchone()
    if row is None or row["chunk_count"] == 0:
        raise ValueError(f"Document {document_id} does not exist or has no chunks.")
    return {
        "document_id": document_id,
        "chunk_count": int(row["chunk_count"]),
        "embedded_count": int(row["embedded_count"]),
        "dimensions": row["min_dimensions"] if row["min_dimensions"] == row["max_dimensions"] else None,
        "complete": row["chunk_count"] == row["embedded_count"]
            and row["min_dimensions"] == row["max_dimensions"],
    }
