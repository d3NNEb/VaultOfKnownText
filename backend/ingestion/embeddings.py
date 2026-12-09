"""Local embedding generation and transactional vector persistence."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import struct

from backend.core.database import connect
from backend.engines.base import InferenceEngine
from backend.ingestion.chunking import DocumentChunk, split_chunk_by_token_limit


DEFAULT_MAX_EMBEDDING_TOKENS = 450
DEFAULT_TOKEN_OVERLAP_WORDS = 40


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
    max_tokens: int = DEFAULT_MAX_EMBEDDING_TOKENS,
    overlap_words: int = DEFAULT_TOKEN_OVERLAP_WORDS,
) -> EmbeddingResult:
    """Token-bound chunks, generate vectors, then persist chunks and vectors atomically.

    Providers that expose count_tokens are used to split oversized chunks with
    their own model tokenizer. The original indexed chunks and vectors remain
    untouched if tokenization or embedding fails.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1.")
    if overlap_words < 0:
        raise ValueError("overlap_words cannot be negative.")

    with connect(database_path) as connection:
        rows = connection.execute(
            """
            SELECT c.id, c.chunk_index, c.text, c.heading, c.page_number, c.chapter
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.document_id = ?
            ORDER BY c.chunk_index
            """,
            (document_id,),
        ).fetchall()

    if not rows:
        raise ValueError(f"Document {document_id} has no indexed chunks.")

    original_ids = [int(row["id"]) for row in rows]
    original_texts = [str(row["text"]) for row in rows]
    token_counter = getattr(engine, "count_tokens", None)
    prepared_chunks: list[DocumentChunk] = []

    for row in rows:
        chunk = DocumentChunk(
            chunk_index=int(row["chunk_index"]),
            text=str(row["text"]),
            heading=row["heading"],
            page_number=row["page_number"],
            chapter=row["chapter"],
        )
        if callable(token_counter):
            original_token_count = token_counter(chunk.text)
            if original_token_count is None:
                # Providers without tokenizer support use the conservative
                # ingestion word limit and retain their existing chunking.
                prepared_chunks.append(chunk)
            else:
                def count_candidate(text: str) -> int:
                    if text == chunk.text:
                        return original_token_count
                    return token_counter(text)

                prepared_chunks.extend(split_chunk_by_token_limit(
                    chunk,
                    count_candidate,
                    max_tokens=max_tokens,
                    overlap_words=overlap_words,
                ))
        else:
            prepared_chunks.append(chunk)

    prepared_chunks = [
        DocumentChunk(
            chunk_index=index,
            text=chunk.text,
            heading=chunk.heading,
            page_number=chunk.page_number,
            chapter=chunk.chapter,
        )
        for index, chunk in enumerate(prepared_chunks)
    ]
    texts = [chunk.text for chunk in prepared_chunks]
    chunks_changed = (
        len(prepared_chunks) != len(rows)
        or texts != original_texts
    )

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
        if current_ids != original_ids or current_texts != original_texts:
            raise RuntimeError("Document chunks changed during embedding; retry the operation.")

        if chunks_changed:
            connection.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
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
                    for chunk in prepared_chunks
                ],
            )
            new_rows = connection.execute(
                "SELECT id FROM chunks WHERE document_id = ? ORDER BY chunk_index",
                (document_id,),
            ).fetchall()
            chunk_ids = [int(row["id"]) for row in new_rows]
        else:
            chunk_ids = original_ids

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
