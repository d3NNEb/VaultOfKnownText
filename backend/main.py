"""JSON Lines entry point for the VaultOfKnownText local backend."""
from __future__ import annotations

import json
import sys
import traceback

from backend.core.database import initialize_database
from backend.core.engine_manager import EngineManager
from backend.core.paths import ensure_app_directories


def emit(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\\n")
    sys.stdout.flush()


def handle(message: dict, engines: EngineManager) -> bool:
    message_type = message.get("type")
    if message_type == "ping":
        emit({"type": "ready", "message": "Private local backend connected. The llama.cpp provider adapter is available; its model servers are not started yet."})
    elif message_type == "initialize":
        paths = ensure_app_directories()
        initialize_database(paths["database"])
        emit({"type": "initialized", "database": str(paths["database"])})
    elif message_type == "engine_status":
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
        vectors = engines.engine.embed(texts)
        emit({"type": "engine_embed_result", "request_id": message.get("request_id"), "vectors": vectors})
    elif message_type == "shutdown":
        engines.close()
        return False
    else:
        emit({"type": "error", "message": f"Unsupported backend message: {message_type!r}"})
    return True


def main() -> int:
    engines = EngineManager()
    try:
        paths = ensure_app_directories()
        initialize_database(paths["database"])
        emit({"type": "ready", "message": "Local backend ready. Inference provider abstraction is available; model runtime is not started yet."})
        for line in sys.stdin:
            if not line.strip():
                continue
            message = None
            try:
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("Message must be a JSON object.")
                if not handle(message, engines):
                    break
            except Exception as exc:
                request_id = message.get("request_id") if isinstance(message, dict) else None
                emit({"type": "error", "message": str(exc), "request_id": request_id})
        return 0
    except Exception as exc:
        emit({"type": "error", "message": str(exc), "details": traceback.format_exc()})
        return 1
    finally:
        engines.close()


if __name__ == "__main__":
    raise SystemExit(main())
