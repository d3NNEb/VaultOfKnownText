"""Deterministic paragraph-aware chunking for extracted documents."""
from __future__ import annotations

from dataclasses import dataclass

from backend.ingestion.extractors import ExtractedBlock


@dataclass(frozen=True)
class DocumentChunk:
    chunk_index: int
    text: str
    heading: str | None = None
    page_number: int | None = None
    chapter: str | None = None


def chunk_blocks(
    blocks: tuple[ExtractedBlock, ...] | list[ExtractedBlock],
    *,
    max_words: int = 450,
    overlap_words: int = 60,
) -> tuple[DocumentChunk, ...]:
    """Pack nearby paragraphs into bounded chunks without mixing source locations.

    Word counts are a deterministic size heuristic, not model-token counts.
    Adjacent blocks are combined only when their source metadata is identical.
    """
    if max_words < 1:
        raise ValueError("max_words must be at least 1.")
    if overlap_words < 0 or overlap_words >= max_words:
        raise ValueError("overlap_words must be between 0 and max_words - 1.")

    groups: list[tuple[tuple[str | None, int | None, str | None], list[str]]] = []
    for block in blocks:
        words = block.text.split()
        if not words:
            continue
        metadata = (block.heading, block.page_number, block.chapter)
        if not groups or groups[-1][0] != metadata:
            groups.append((metadata, []))
        groups[-1][1].extend(words)

    result: list[DocumentChunk] = []
    step = max_words - overlap_words
    for metadata, words in groups:
        for start in range(0, len(words), step):
            window = words[start:start + max_words]
            if not window:
                break
            result.append(DocumentChunk(
                chunk_index=len(result),
                text=" ".join(window),
                heading=metadata[0],
                page_number=metadata[1],
                chapter=metadata[2],
            ))
            if start + max_words >= len(words):
                break

    return tuple(result)
