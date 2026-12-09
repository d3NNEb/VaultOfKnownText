# Architecture

## Process boundaries

- Electron main process owns the window, lifecycle, and child-process supervision.
- Renderer is sandboxed and communicates only through the preload bridge.
- Python backend communicates with Electron through newline-delimited JSON on stdin/stdout.
- Backend owns SQLite, extraction, indexing, retrieval, folder monitoring, and inference orchestration.
- llama.cpp will run as a separately supervised local process when inference is introduced.

## Data flow

1. Folder watcher and reconciliation discover supported files.
2. Extractors produce normalized text and location metadata.
3. Chunker creates overlapping passages while retaining page, chapter, and heading metadata.
4. Local embedding model creates vectors.
5. SQLite stores documents, chunks, vectors, and FTS5 entries.
6. Query processing combines lexical and semantic retrieval.
7. Evidence validation determines whether retrieved passages support an answer.
8. LLM generates a grounded response with source IDs.
9. Application validates source IDs and persists citations.

## Strict grounding

The model is not an authority for facts about the user's collection. Answers must be supported by retrieved passages. If retrieval confidence or evidence coverage is insufficient, the application must abstain. Citation IDs must resolve to real chunks and source locations; the model cannot invent page numbers or filenames.

## Offline guarantees

- No telemetry or analytics.
- No external API calls.
- No runtime model downloads.
- Any local inference HTTP interface binds only to loopback.
- Build-time model acquisition is explicit, pinned, license-checked, and separate from runtime.
