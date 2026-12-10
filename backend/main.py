"""JSON Lines entry point for the VaultOfKnownText local backend."""
from __future__ import annotations

import json
import sys
import traceback

from backend.core.database import connect, initialize_database
from backend.answering.qa import answer_question
from backend.answering.conversations import (
    delete_conversation, get_conversation, list_conversations,
)
from backend.core.engine_manager import EngineManager
from backend.core.folder_watcher import FolderWatcher
from backend.core.paths import ensure_app_directories
from backend.ingestion.embeddings import embed_document, get_embedding_status
from backend.retrieval.hybrid import hybrid_search
from backend.ingestion.folders import (
    add_watched_folder,
    list_watched_folders,
    remove_watched_folder,
    register_folder_inventory,
)
from backend.ingestion.service import (
    create_library,
    delete_library,
    delete_document,
    clear_document_exclusion,
    rename_library,
    ingest_document,
)


def emit(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def handle(message: dict, engines: EngineManager, watcher: FolderWatcher) -> bool:
    message_type = message.get("type")
    if message_type == "ping":
        emit({"type": "ready", "message": "Private local backend connected. The llama.cpp provider adapter is available; its model servers are not started yet."})
    elif message_type == "initialize":
        paths = ensure_app_directories()
        initialize_database(paths["database"])
        emit({"type": "initialized", "database": str(paths["database"])})
    elif message_type == "library_create":
        name = message.get("name")
        if not isinstance(name, str):
            raise ValueError("library_create requires a name string.")
        paths = ensure_app_directories()
        library_id = create_library(paths["database"], name)
        emit({"type": "library_created", "library_id": library_id, "name": name.strip()})
    elif message_type == "library_list":
        paths = ensure_app_directories()
        with connect(paths["database"]) as connection:
            libraries = [
                dict(row) for row in connection.execute(
                    "SELECT id, name, created_at FROM libraries ORDER BY id"
                ).fetchall()
            ]
        emit({"type": "library_list", "libraries": libraries})
    elif message_type == "library_rename":
        library_id = message.get("library_id")
        name = message.get("name")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("library_rename requires an integer library_id.")
        if not isinstance(name, str):
            raise ValueError("library_rename requires a name string.")
        paths = ensure_app_directories()
        renamed = rename_library(paths["database"], library_id, name)
        emit({"type": "library_renamed", "library_id": library_id, "renamed": renamed, "name": name.strip()})
    elif message_type == "library_delete":
        library_id = message.get("library_id")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("library_delete requires an integer library_id.")
        paths = ensure_app_directories()
        deleted = delete_library(paths["database"], library_id)
        emit({
            "type": "library_deleted",
            "library_id": library_id,
            "deleted": deleted,
            "indexed_documents_deleted": deleted,
            "conversations_deleted": deleted,
            "source_files_modified": False,
        })
    elif message_type == "conversation_list":
        library_id = message.get("library_id")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("conversation_list requires an integer library_id.")
        paths = ensure_app_directories()
        emit({
            "type": "conversation_list",
            "library_id": library_id,
            "conversations": list_conversations(paths["database"], library_id),
        })
    elif message_type == "conversation_delete":
        library_id = message.get("library_id")
        conversation_id = message.get("conversation_id")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("conversation_delete requires an integer library_id.")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("conversation_delete requires a non-empty conversation_id.")
        paths = ensure_app_directories()
        deleted = delete_conversation(paths["database"], library_id, conversation_id)
        emit({
            "type": "conversation_deleted",
            "request_id": message.get("request_id"),
            "library_id": library_id,
            "conversation_id": conversation_id,
            "deleted": deleted,
        })
    elif message_type == "conversation_get":
        library_id = message.get("library_id")
        conversation_id = message.get("conversation_id")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("conversation_get requires an integer library_id.")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("conversation_get requires a non-empty conversation_id.")
        paths = ensure_app_directories()
        conversation = get_conversation(paths["database"], library_id, conversation_id)
        emit({
            "type": "conversation",
            "library_id": library_id,
            "conversation": conversation,
        })
    elif message_type == "folder_add":
        library_id = message.get("library_id")
        folder_path = message.get("path")
        recursive = message.get("recursive", True)
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("folder_add requires an integer library_id.")
        if not isinstance(folder_path, str) or not folder_path.strip():
            raise ValueError("folder_add requires a non-empty path string.")
        if not isinstance(recursive, bool):
            raise ValueError("folder_add recursive must be a boolean.")
        paths = ensure_app_directories()
        folder_id = add_watched_folder(
            paths["database"], library_id, folder_path, recursive=recursive
        )
        discovered = register_folder_inventory(paths["database"], folder_id)
        watcher.start()
        watch_status = watcher.request_sync(folder_id)
        emit({
            "type": "folder_added",
            "request_id": message.get("request_id"),
            "folder_id": folder_id,
            "discovered": discovered,
            "queued": True,
            "watcher": watch_status,
        })
    elif message_type == "folder_list":
        library_id = message.get("library_id")
        if library_id is not None and (
            not isinstance(library_id, int) or isinstance(library_id, bool)
        ):
            raise ValueError("folder_list library_id must be an integer when provided.")
        paths = ensure_app_directories()
        emit({
            "type": "folder_list",
            "folders": list_watched_folders(paths["database"], library_id),
        })
    elif message_type == "folder_sync":
        folder_id = message.get("folder_id")
        if not isinstance(folder_id, int) or isinstance(folder_id, bool):
            raise ValueError("folder_sync requires an integer folder_id.")
        status = watcher.request_sync(folder_id)
        emit({
            "type": "folder_sync_queued",
            "request_id": message.get("request_id"),
            "folder_id": folder_id,
            "queued": True,
            "watcher": status,
        })
    elif message_type == "folder_remove":
        folder_id = message.get("folder_id")
        if not isinstance(folder_id, int) or isinstance(folder_id, bool):
            raise ValueError("folder_remove requires an integer folder_id.")
        paths = ensure_app_directories()
        removed = remove_watched_folder(paths["database"], folder_id)
        emit({
            "type": "folder_removed",
            "folder_id": folder_id,
            "removed": removed,
            "indexed_documents_retained": True,
        })
    elif message_type == "folder_sync_status":
        emit({"type": "folder_sync_status", **watcher.status()})
    elif message_type == "folder_watch_start":
        interval = message.get("interval_seconds", 30)
        status = watcher.start(interval)
        emit({"type": "folder_watch_started", **status})
    elif message_type == "folder_watch_stop":
        emit({"type": "folder_watch_stopped", **watcher.stop()})
    elif message_type == "folder_watch_status":
        emit({"type": "folder_watch_status", **watcher.status()})
    elif message_type == "document_ingest":
        library_id = message.get("library_id")
        source_path = message.get("path")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("document_ingest requires an integer library_id.")
        if not isinstance(source_path, str) or not source_path.strip():
            raise ValueError("document_ingest requires a non-empty path string.")
        max_words = int(message.get("max_words", 450))
        overlap_words = int(message.get("overlap_words", 60))
        paths = ensure_app_directories()
        clear_document_exclusion(paths["database"], library_id, source_path)
        result = ingest_document(
            paths["database"],
            library_id,
            source_path,
            max_words=max_words,
            overlap_words=overlap_words,
        )
        embedded_chunks = 0
        embedding_error = None
        embedding_ready = False
        embedding_complete = get_embedding_status(paths["database"], result.document_id)["complete"]
        try:
            with engines.operation_lock:
                engine_status = engines.engine.status()
                embedding_ready = engine_status.state == "ready" and "embeddings" in engine_status.capabilities
                if embedding_ready and not embedding_complete:
                    embedded = embed_document(paths["database"], result.document_id, engines.engine)
                    embedded_chunks = embedded.embedded_chunks
                    embedding_complete = True
            with connect(paths["database"]) as connection:
                if embedding_complete:
                    connection.execute(
                        "UPDATE documents SET status = 'indexed', error_message = NULL WHERE id = ?",
                        (result.document_id,),
                    )
                else:
                    connection.execute(
                        "UPDATE documents SET status = 'queued', error_message = NULL WHERE id = ?",
                        (result.document_id,),
                    )
        except Exception as exc:
            embedding_error = str(exc)
            with connect(paths["database"]) as connection:
                connection.execute(
                    "UPDATE documents SET status = 'error', error_message = ? WHERE id = ?",
                    (embedding_error, result.document_id),
                )
        emit({
            "type": "document_ingested",
            "request_id": message.get("request_id"),
            "document_id": result.document_id,
            "status": "error" if embedding_error else result.status,
            "chunk_count": result.chunk_count,
            "sha256": result.sha256,
            "embedded_chunks": embedded_chunks,
            "embedding_error": embedding_error,
            "queued": not embedding_complete and embedding_error is None,
        })
    elif message_type == "document_embed":
        document_id = message.get("document_id")
        batch_size = message.get("batch_size", 32)
        if not isinstance(document_id, int) or isinstance(document_id, bool):
            raise ValueError("document_embed requires an integer document_id.")
        if not isinstance(batch_size, int) or isinstance(batch_size, bool):
            raise ValueError("document_embed batch_size must be an integer.")
        paths = ensure_app_directories()
        with engines.operation_lock:
            result = embed_document(
                paths["database"],
                document_id,
                engines.engine,
                batch_size=batch_size,
            )
        emit({
            "type": "document_embedded",
            "request_id": message.get("request_id"),
            "document_id": result.document_id,
            "embedded_chunks": result.embedded_chunks,
            "dimensions": result.dimensions,
        })
    elif message_type == "document_embedding_status":
        document_id = message.get("document_id")
        if not isinstance(document_id, int) or isinstance(document_id, bool):
            raise ValueError("document_embedding_status requires an integer document_id.")
        paths = ensure_app_directories()
        emit({
            "type": "document_embedding_status",
            **get_embedding_status(paths["database"], document_id),
        })
    elif message_type == "document_list":
        library_id = message.get("library_id")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("document_list requires an integer library_id.")
        paths = ensure_app_directories()
        with connect(paths["database"]) as connection:
            documents = [
                dict(row) for row in connection.execute(
                    """
                    SELECT d.id, d.folder_id, d.path, d.filename, d.extension, d.sha256,
                           d.size_bytes, d.modified_at, d.status, d.indexed_at,
                           (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count,
                           (SELECT COUNT(*) FROM embeddings e
                            JOIN chunks ec ON ec.id = e.chunk_id
                            WHERE ec.document_id = d.id) AS embedded_count
                    FROM documents d
                    WHERE d.library_id = ?
                    ORDER BY d.filename COLLATE NOCASE
                    """,
                    (library_id,),
                ).fetchall()
            ]
        emit({"type": "document_list", "library_id": library_id, "documents": documents})
    elif message_type == "document_delete":
        library_id = message.get("library_id")
        source_path = message.get("path")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("document_delete requires an integer library_id.")
        if not isinstance(source_path, str) or not source_path.strip():
            raise ValueError("document_delete requires a non-empty path string.")
        paths = ensure_app_directories()
        deleted = delete_document(paths["database"], library_id, source_path)
        emit({"type": "document_deleted", "deleted": deleted, "path": source_path})
    elif message_type == "library_search":
        library_id = message.get("library_id")
        query = message.get("query")
        limit = message.get("limit", 8)
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("library_search requires an integer library_id.")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("library_search requires a non-empty query string.")
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise ValueError("library_search limit must be an integer.")
        paths = ensure_app_directories()
        with engines.operation_lock:
            results = hybrid_search(
                paths["database"],
                library_id,
                query,
                engines.engine,
                limit=limit,
            )
        emit({
            "type": "library_search_result",
            "request_id": message.get("request_id"),
            "library_id": library_id,
            "query": query,
            "result_count": len(results),
            "results": [result.to_dict() for result in results],
        })
    elif message_type == "library_ask":
        library_id = message.get("library_id")
        question = message.get("question")
        conversation_id = message.get("conversation_id")
        limit = message.get("limit", 6)
        knowledge_mode = message.get("knowledge_mode", "documents_only")
        explore_follow_up = message.get("explore_follow_up", False)
        retrieval_query = message.get("retrieval_query")
        display_question = message.get("display_question")
        prior_source_chunk_ids = message.get("prior_source_chunk_ids")
        general_knowledge_follow_up = message.get("general_knowledge_follow_up", False)
        if not isinstance(general_knowledge_follow_up, bool):
            raise ValueError("library_ask general_knowledge_follow_up must be a boolean.")
        if not isinstance(explore_follow_up, bool):
            raise ValueError("library_ask explore_follow_up must be a boolean.")
        if knowledge_mode not in {"documents_only", "documents_and_general"}:
            raise ValueError("library_ask knowledge_mode must be documents_only or documents_and_general.")
        if not isinstance(library_id, int) or isinstance(library_id, bool):
            raise ValueError("library_ask requires an integer library_id.")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("library_ask requires a non-empty question string.")
        if conversation_id is not None and not isinstance(conversation_id, str):
            raise ValueError("conversation_id must be a string when provided.")
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise ValueError("library_ask limit must be an integer.")
        paths = ensure_app_directories()
        with engines.operation_lock:
            result = answer_question(
                paths["database"],
                library_id,
                question,
                engines.engine,
                conversation_id=conversation_id,
                limit=limit,
                knowledge_mode=knowledge_mode,
                explore_follow_up=explore_follow_up,
                retrieval_query=retrieval_query,
                display_question=display_question,
                prior_source_chunk_ids=prior_source_chunk_ids,
                general_knowledge_follow_up=general_knowledge_follow_up,
            )
        payload = result.to_dict()
        payload.update({
            "type": "library_answer",
            "request_id": message.get("request_id"),
            "library_id": library_id,
        })
        emit(payload)
    elif message_type == "engine_status":
        with engines.operation_lock:
            status = engines.engine.status()
        emit({
            "type": "engine_status",
            "provider": status.provider_id,
            "state": status.state,
            "detail": status.detail,
            "capabilities": list(status.capabilities),
        })
    elif message_type == "engine_select":
        provider = message.get("provider")
        config = message.get("config", {})
        if not isinstance(provider, str) or not isinstance(config, dict):
            raise ValueError("engine_select requires a provider string and config object.")
        engines.select_provider(provider, config)
        emit({"type": "engine_selected", "provider": engines.provider_id})
    elif message_type == "engine_start":
        engines.start()
        paths = ensure_app_directories()
        # Resume pending standalone documents added while the engine was unavailable.
        with connect(paths["database"]) as connection:
            pending_documents = [
                int(row["id"]) for row in connection.execute(
                    """
                    SELECT d.id
                    FROM documents d
                    WHERE d.folder_id IS NULL
                      AND d.status IN ('queued', 'indexed')
                      AND (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id)
                          > (SELECT COUNT(*) FROM embeddings e
                             JOIN chunks ec ON ec.id = e.chunk_id
                             WHERE ec.document_id = d.id)
                    ORDER BY d.id
                    """
                ).fetchall()
            ]
        for document_id in pending_documents:
            try:
                with engines.operation_lock:
                    embed_document(paths["database"], document_id, engines.engine)
                with connect(paths["database"]) as connection:
                    connection.execute(
                        "UPDATE documents SET status = 'indexed', error_message = NULL WHERE id = ?",
                        (document_id,),
                    )
            except Exception as exc:
                with connect(paths["database"]) as connection:
                    connection.execute(
                        "UPDATE documents SET status = 'error', error_message = ? WHERE id = ?",
                        (str(exc), document_id),
                    )
        for folder in list_watched_folders(paths["database"]):
            register_folder_inventory(paths["database"], int(folder["id"]))
        watcher.start()
        for folder in list_watched_folders(paths["database"]):
            watcher.request_sync(int(folder["id"]))
        with engines.operation_lock:
            status = engines.engine.status()
        emit({
            "type": "engine_started",
            "provider": status.provider_id,
            "state": status.state,
            "detail": status.detail,
            "capabilities": list(status.capabilities),
        })
    elif message_type == "engine_stop":
        engines.stop()
        emit({"type": "engine_stopped", "provider": engines.provider_id})
    elif message_type == "engine_chat":
        messages = message.get("messages")
        if not isinstance(messages, list):
            raise ValueError("engine_chat requires a messages array.")
        with engines.operation_lock:
            answer = engines.engine.chat(
                messages,
                temperature=float(message.get("temperature", 0.2)),
                max_tokens=int(message.get("max_tokens", 1024)),
            )
        emit({"type": "engine_chat_result", "request_id": message.get("request_id"), "content": answer})
    elif message_type == "engine_embed":
        texts = message.get("texts")
        if not isinstance(texts, list):
            raise ValueError("engine_embed requires a texts array.")
        with engines.operation_lock:
            vectors = engines.engine.embed(texts)
        emit({"type": "engine_embed_result", "request_id": message.get("request_id"), "vectors": vectors})
    elif message_type == "shutdown":
        watcher.stop()
        engines.close()
        return False
    else:
        emit({"type": "error", "message": f"Unsupported backend message: {message_type!r}"})
    return True


def main() -> int:
    engines = EngineManager()
    watcher = None
    try:
        paths = ensure_app_directories()
        initialize_database(paths["database"])
        watcher = FolderWatcher(paths["database"], engines, engine_lock=engines.operation_lock)
        emit({"type": "ready", "message": "Local backend ready. Inference provider abstraction is available; model runtime is not started yet."})
        for line in sys.stdin:
            if not line.strip():
                continue
            message = None
            try:
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("Message must be a JSON object.")
                if not handle(message, engines, watcher):
                    break
            except Exception as exc:
                request_id = message.get("request_id") if isinstance(message, dict) else None
                emit({"type": "error", "message": str(exc), "request_id": request_id})
        return 0
    except Exception as exc:
        emit({"type": "error", "message": str(exc), "details": traceback.format_exc()})
        return 1
    finally:
        if watcher is not None:
            watcher.stop()
        engines.close()


if __name__ == "__main__":
    raise SystemExit(main())
