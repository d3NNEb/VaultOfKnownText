# Architecture

## Process boundaries

- Electron main process owns the window and Python backend child-process lifecycle.
- Renderer is sandboxed and communicates only through the preload bridge.
- Python backend communicates with Electron through newline-delimited JSON on stdin/stdout.
- Backend owns SQLite, extraction, indexing, retrieval, folder monitoring, and inference orchestration.
- The backend depends on a provider-neutral `InferenceEngine` contract. A registry selects exactly one provider for the application session; llama.cpp is the first implementation. Future engines implement the same contract and are selected through configuration, without changing retrieval or UI code.
- The selected llama.cpp provider communicates with its local OpenAI-compatible chat and embeddings endpoints. The generation and embedding models may use separate llama.cpp server instances, but both are managed as one provider/runtime family.
- The backend's generic `ProcessSupervisor` launches inference servers without a shell, validates loopback-only health URLs, waits for explicit readiness, captures bounded stderr diagnostics, detects early exits, and performs bounded graceful/forced shutdown. `LlamaCppRuntime` uses it to manage separate generation and embedding servers, and the backend exposes explicit engine start/stop commands. Actual runtime binaries and model files are not yet bundled.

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
