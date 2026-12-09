"""Deterministic paragraph-aware and tokenizer-bounded document chunking."""
from __future__ import annotations

from collections.abc import Callable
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
    max_words: int = 300,
    overlap_words: int = 40,
) -> tuple[DocumentChunk, ...]:
    """Pack nearby paragraphs into bounded chunks without mixing source locations.

    Word limits provide a conservative pre-embedding bound. When the selected
    inference engine exposes its tokenizer, embedding preparation applies an
    exact model-token limit before vectors are generated.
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


def split_chunk_by_token_limit(
    chunk: DocumentChunk,
    token_count: Callable[[str], int],
    *,
    max_tokens: int = 450,
    overlap_words: int = 40,
) -> tuple[DocumentChunk, ...]:
    """Split one chunk at word boundaries using the model's actual tokenizer."""
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1.")
    if overlap_words < 0:
        raise ValueError("overlap_words cannot be negative.")

    words = chunk.text.split()
    if not words:
        return ()
    original_count = token_count(chunk.text)
    if not isinstance(original_count, int) or isinstance(original_count, bool) or original_count < 0:
        raise ValueError("Tokenizer returned an invalid token count.")
    if original_count <= max_tokens:
        return (chunk,)

    pieces: list[DocumentChunk] = []
    start = 0
    while start < len(words):
        low = start + 1
        high = len(words)
        best_end: int | None = None

        # Find the longest word-boundary segment that fits the exact token cap.
        while low <= high:
            middle = (low + high) // 2
            candidate = " ".join(words[start:middle])
            count = token_count(candidate)
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise ValueError("Tokenizer returned an invalid token count.")
            if count <= max_tokens:
                best_end = middle
                low = middle + 1
            else:
                high = middle - 1

        if best_end is None:
            raise ValueError(
                "A single whitespace-delimited word exceeds the embedding token limit."
            )

        pieces.append(DocumentChunk(
            chunk_index=chunk.chunk_index + len(pieces),
            text=" ".join(words[start:best_end]),
            heading=chunk.heading,
            page_number=chunk.page_number,
            chapter=chunk.chapter,
        ))
        if best_end >= len(words):
            break
        start = max(start + 1, best_end - overlap_words)

    return tuple(pieces)
