"""Hybrid keyword and semantic retrieval for a local document library."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import struct

from backend.core.database import connect
from backend.engines.base import InferenceEngine


@dataclass(frozen=True)
class SearchResult:
    chunk_id: int
    document_id: int
    filename: str
    path: str
    chunk_index: int
    text: str
    heading: str | None
    page_number: int | None
    chapter: str | None
    score: float
    fts_rank: int | None
    semantic_rank: int | None
    fts_score: float | None
    semantic_score: float | None

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "filename": self.filename,
            "path": self.path,
            "chunk_index": self.chunk_index,
            "text": self.text,
            "heading": self.heading,
            "page_number": self.page_number,
            "chapter": self.chapter,
            "score": self.score,
            "fts_rank": self.fts_rank,
            "semantic_rank": self.semantic_rank,
            "fts_score": self.fts_score,
            "semantic_score": self.semantic_score,
        }


def _fts_query_terms(query: str) -> str:
    terms = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
    unique_terms = list(dict.fromkeys(term for term in terms if term.strip()))[:32]
    return " OR ".join(f'"{term}"' for term in unique_terms)


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        raise ValueError("Cannot compare an embedding vector with zero magnitude.")
    return dot / (left_norm * right_norm)


def hybrid_search(
    database_path: Path,
    library_id: int,
    query: str,
    engine: InferenceEngine,
    *,
    limit: int = 8,
    candidate_limit: int = 100,
    rrf_k: int = 60,
    preferred_chunk_ids: list[int] | None = None,
) -> list[SearchResult]:
    """Search FTS5 and vectors, then combine ranks with reciprocal-rank fusion."""
    if not isinstance(library_id, int) or isinstance(library_id, bool) or library_id < 1:
        raise ValueError("library_id must be a positive integer.")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty.")
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100.")
    if candidate_limit < limit or candidate_limit > 1000:
        raise ValueError("candidate_limit must be between limit and 1000.")
    if rrf_k < 1:
        raise ValueError("rrf_k must be a positive integer.")
    if preferred_chunk_ids is not None and (
        not isinstance(preferred_chunk_ids, list)
        or any(not isinstance(item, int) or isinstance(item, bool) or item < 1
               for item in preferred_chunk_ids)
    ):
        raise ValueError("preferred_chunk_ids must be a list of positive integers.")

    terms = _fts_query_terms(query)
    with connect(database_path) as connection:
        library = connection.execute(
            "SELECT id FROM libraries WHERE id = ?", (library_id,)
        ).fetchone()
        if library is None:
            raise ValueError(f"Library {library_id} does not exist.")

        fts_rows = []
        if terms:
            fts_rows = connection.execute(
                """
                SELECT c.id AS chunk_id, bm25(chunks_fts, 1.0, 2.0) AS fts_score
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                JOIN documents d ON d.id = c.document_id
                WHERE chunks_fts MATCH ? AND d.library_id = ?
                ORDER BY fts_score ASC, c.id ASC
                LIMIT ?
                """,
                (terms, library_id, candidate_limit),
            ).fetchall()

        vector_rows = connection.execute(
            """
            SELECT c.id AS chunk_id, e.dimensions, e.vector
            FROM embeddings e
            JOIN chunks c ON c.id = e.chunk_id
            JOIN documents d ON d.id = c.document_id
            WHERE d.library_id = ?
            ORDER BY c.id
            """,
            (library_id,),
        ).fetchall()

        chunk_metadata = {}
        if fts_rows or vector_rows or preferred_chunk_ids:
            ids = sorted({
                int(row["chunk_id"]) for row in fts_rows
            } | {
                int(row["chunk_id"]) for row in vector_rows
            } | set(preferred_chunk_ids or []))
            placeholders = ",".join("?" for _ in ids)
            metadata_rows = connection.execute(
                f"""
                SELECT c.id AS chunk_id, c.document_id, c.chunk_index, c.text,
                       c.heading, c.page_number, c.chapter, d.filename, d.path
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE d.library_id = ? AND c.id IN ({placeholders})
                """,
                (library_id, *ids),
            ).fetchall()
            chunk_metadata = {int(row["chunk_id"]): dict(row) for row in metadata_rows}

    fts_ranks = {
        int(row["chunk_id"]): rank
        for rank, row in enumerate(fts_rows, start=1)
    }
    fts_scores = {
        int(row["chunk_id"]): float(row["fts_score"])
        for row in fts_rows
    }

    semantic_ranks: dict[int, int] = {}
    semantic_scores: dict[int, float] = {}
    if vector_rows:
        query_vectors = engine.embed([query.strip()])
        if not isinstance(query_vectors, list) or len(query_vectors) != 1:
            raise ValueError("Embedding provider must return exactly one query vector.")
        query_vector = query_vectors[0]
        if not isinstance(query_vector, list) or not query_vector:
            raise ValueError("Embedding provider returned an empty query vector.")
        query_vector = [float(value) for value in query_vector]
        if not all(math.isfinite(value) for value in query_vector):
            raise ValueError("Embedding provider returned a non-finite query vector.")

        stored_dimensions = {int(row["dimensions"]) for row in vector_rows}
        if stored_dimensions != {len(query_vector)}:
            raise ValueError(
                "Stored embedding dimensions do not match the query model; re-embed the library."
            )

        scored_vectors = []
        for row in vector_rows:
            dimensions = int(row["dimensions"])
            blob = bytes(row["vector"])
            if len(blob) != dimensions * 4:
                raise ValueError(f"Stored embedding for chunk {row['chunk_id']} has an invalid byte length.")
            vector = list(struct.unpack(f"<{dimensions}f", blob))
            if not all(math.isfinite(value) for value in vector):
                raise ValueError(f"Stored embedding for chunk {row['chunk_id']} contains non-finite values.")
            similarity = _cosine_similarity(query_vector, vector)
            scored_vectors.append((int(row["chunk_id"]), similarity))

        scored_vectors.sort(key=lambda item: (-item[1], item[0]))
        semantic_candidates = scored_vectors[:candidate_limit]
        preferred_ids = [
            chunk_id for chunk_id in dict.fromkeys(preferred_chunk_ids or [])
            if chunk_id in chunk_metadata
        ]
        preferred_set = set(preferred_ids)
        ranked_ids = preferred_ids + [
            chunk_id for chunk_id, _ in semantic_candidates
            if chunk_id not in preferred_set
        ]
        semantic_ranks = {
            chunk_id: rank for rank, chunk_id in enumerate(ranked_ids, start=1)
        }
        semantic_scores = dict(scored_vectors)

    all_ids = set(fts_ranks) | set(semantic_ranks)
    results = []
    for chunk_id in all_ids:
        metadata = chunk_metadata.get(chunk_id)
        if metadata is None:
            continue
        fts_rank = fts_ranks.get(chunk_id)
        semantic_rank = semantic_ranks.get(chunk_id)
        fused_score = (
            (1.0 / (rrf_k + fts_rank) if fts_rank is not None else 0.0)
            + (1.0 / (rrf_k + semantic_rank) if semantic_rank is not None else 0.0)
        )
        results.append(SearchResult(
            chunk_id=chunk_id,
            document_id=int(metadata["document_id"]),
            filename=str(metadata["filename"]),
            path=str(metadata["path"]),
            chunk_index=int(metadata["chunk_index"]),
            text=str(metadata["text"]),
            heading=metadata["heading"],
            page_number=metadata["page_number"],
            chapter=metadata["chapter"],
            score=fused_score,
            fts_rank=fts_rank,
            semantic_rank=semantic_rank,
            fts_score=fts_scores.get(chunk_id),
            semantic_score=semantic_scores.get(chunk_id),
        ))

    results.sort(key=lambda item: (-item.score, item.chunk_id))
    return results[:limit]
