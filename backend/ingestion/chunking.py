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
    """Pack paragraphs into bounded chunks without mixing source locations.

    Word counts are used only as a deterministic chunk-size heuristic; they
    are not represented as model tokenizer token counts in the database.
    """
    if max_words < 1:
        raise ValueError("max_words must be at least 1.")
    if overlap_words < 0 or overlap_words >= max_words:
        raise ValueError("overlap_words must be between 0 and max_words - 1.")

    output: list[DocumentChunk] = []
    current_words: list[str] = []
    current_meta: tuple[str | None, int | None, str | None] | None = None

    def emit(words: list[str], meta: tuple[str | None, int | None, str | None]) -> None:
        text = " ".join(words).strip()
        if text:
            output.append(DocumentChunk(
                chunk_index=len(output),
                text=text,
                heading=meta[0],
                page_number=meta[1],
                chapter=meta[2],
            ))

    def flush(*, carry_overlap: bool = False) -> list[str]:
        nonlocal current_words
        if current_words and current_meta is not None:
            emit(current_words, current_meta)
        carry = current_words[-overlap_words:] if carry_overlap and overlap_words else []
        current_words = list(carry)
        return carry

    for block in blocks:
        words = block.text.split()
        if not words:
            continue
        meta = (block.heading, block.page_number, block.chapter)

        if current_meta is not None and meta != current_meta:
            flush()
        current_meta = meta

        position = 0
        while position < len(words):
            available = max_words - len(current_words)
            take = min(available, len(words) - position)
            current_words.extend(words[position:position + take])
            position += take

            if len(current_words) == max_words:
                carry = flush(carry_overlap=position < len(words) or True)
                # Do not repeat an entire block if it exactly filled a chunk;
                # subsequent content may continue in the same source block.
                if position >= len(words) and not carry:
                    current_words = []
                if position < len(words):
                    continue

        # Paragraph boundary: retain current words so adjacent paragraphs with
        # the same source metadata can share a chunk.

    if current_words and current_meta is not None:
        emit(current_words, current_meta)

    return tuple(output)
