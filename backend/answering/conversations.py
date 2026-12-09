"""Library-scoped conversation listing and history retrieval."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from backend.core.database import connect


def list_conversations(database_path: Path, library_id: int) -> list[dict[str, Any]]:
    with connect(database_path) as connection:
        rows = connection.execute(
            """
            SELECT c.id, c.library_id, c.title, c.created_at, c.updated_at,
                   COUNT(m.id) AS message_count
            FROM conversations c
            LEFT JOIN messages m ON m.conversation_id = c.id
            WHERE c.library_id = ?
            GROUP BY c.id
            ORDER BY c.updated_at DESC, c.created_at DESC
            """,
            (library_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_conversation(
    database_path: Path, library_id: int, conversation_id: str
) -> dict[str, Any] | None:
    with connect(database_path) as connection:
        conversation = connection.execute(
            """
            SELECT id, library_id, title, created_at, updated_at
            FROM conversations
            WHERE id = ? AND library_id = ?
            """,
            (conversation_id, library_id),
        ).fetchone()
        if conversation is None:
            return None

        messages = connection.execute(
            """
            SELECT id, role, content, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY rowid
            """,
            (conversation_id,),
        ).fetchall()

        result_messages = []
        for message in messages:
            sources = connection.execute(
                """
                SELECT ms.chunk_id, ms.relevance, d.id AS document_id,
                       d.filename, d.path, c.chunk_index, c.heading,
                       c.page_number, c.chapter, c.text AS excerpt,
                       ms.source_id, ms.rowid AS source_rowid
                FROM message_sources ms
                JOIN chunks c ON c.id = ms.chunk_id
                JOIN documents d ON d.id = c.document_id
                WHERE ms.message_id = ?
                ORDER BY ms.rowid
                """,
                (message["id"],),
            ).fetchall()
            source_items = [dict(source) for source in sources]
            legacy_ids = [
                f"S{number}"
                for number in sorted({
                    int(value) for value in re.findall(r"\[S(\d+)\]", message["content"])
                })
            ]
            for index, source in enumerate(source_items):
                source.pop("source_rowid", None)
                if not source.get("source_id") and index < len(legacy_ids):
                    source["source_id"] = legacy_ids[index]
            result_messages.append({
                **dict(message),
                "sources": source_items,
            })

    return {**dict(conversation), "messages": result_messages}



def delete_conversation(database_path: Path, library_id: int, conversation_id: str) -> bool:
    """Delete one conversation belonging to the specified library."""
    with connect(database_path) as connection:
        cursor = connection.execute(
            "DELETE FROM conversations WHERE id = ? AND library_id = ?",
            (conversation_id, library_id),
        )
        return cursor.rowcount > 0
