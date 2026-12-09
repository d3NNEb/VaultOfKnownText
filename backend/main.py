"""JSON Lines entry point for the VaultOfKnownText local backend."""
from __future__ import annotations

import json
import sys
import traceback

from core.database import initialize_database
from core.paths import ensure_app_directories


def emit(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(message: dict) -> bool:
    message_type = message.get("type")
    if message_type == "ping":
        emit({"type": "ready", "message": "Private local backend connected. Document ingestion and inference are planned for subsequent milestones."})
    elif message_type == "initialize":
        paths = ensure_app_directories()
        initialize_database(paths["database"])
        emit({"type": "initialized", "database": str(paths["database"])})
    elif message_type == "shutdown":
        return False
    else:
        emit({"type": "error", "message": f"Unsupported backend message: {message_type!r}"})
    return True


def main() -> int:
    try:
        paths = ensure_app_directories()
        initialize_database(paths["database"])
        emit({"type": "ready", "message": "Local backend ready. Knowledge indexing and inference are not yet enabled."})
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("Message must be a JSON object.")
                if not handle(message):
                    break
            except Exception as exc:
                emit({"type": "error", "message": str(exc)})
        return 0
    except Exception as exc:
        emit({"type": "error", "message": str(exc), "details": traceback.format_exc()})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
