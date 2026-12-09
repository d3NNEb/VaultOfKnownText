# Architecture

## Process boundaries

- Electron main process owns the window and Python backend child-process lifecycle.
- The renderer is sandboxed and communicates only through the preload bridge.
- Python backend communicates with Electron through newline-delimited JSON on stdin/stdout.
- Backend owns SQLite, extraction, indexing, retrieval, folder monitoring, and inference orchestration.
- The backend depends on a provider-neutral `InferenceEngine` contract. A registry selects one provider for the application session; llama.cpp is the currently implemented provider.
- The llama.cpp provider communicates with local OpenAI-compatible chat and embeddings endpoints. Generation and embedding use separate server instances managed as one provider/runtime family.
- The process supervisor launches inference servers without a shell, validates loopback-only health URLs, waits for readiness, captures bounded diagnostics, detects early exits, and performs bounded shutdown.
- The packaged Electron main process currently expects a private `runtime/python.exe` and packaged backend dependencies. The repository's runtime acquisition script currently stages llama.cpp binaries only; private Python runtime packaging remains a release task.

## Data flow

1. A user adds files or registers a watched folder.
2. Folder inventory quickly creates visible queued document records.
3. A single background worker scans watched folders and processes documents sequentially.
4. Extractors produce normalized text and source-location metadata.
5. Chunking creates overlapping passages while retaining page, chapter, and heading metadata.
6. The local embedding model creates vectors.
7. SQLite stores documents, chunks, vectors, and FTS5 entries.
8. Query processing combines lexical and semantic retrieval using reciprocal-rank fusion.
9. The local generation model answers using retrieved passages and returns source markers.
10. The application validates source IDs and persists conversation messages and source references.

## Grounding and citations

The answer prompt instructs the model to use retrieved passages as evidence, treat document text as untrusted content, and abstain when evidence is insufficient. The application validates that source markers resolve to passages retrieved for the current turn. Conversation history may provide follow-up context, but prior conversation messages are not evidence for the current answer.

Source-ID validation is not a formal entailment check. A valid citation marker does not mathematically prove that every sentence is supported by the cited passage; users should inspect the source excerpts, especially for important decisions.

## Local processing and network behavior

- Document extraction, chunking, indexing, retrieval, embeddings, and answer generation are designed to run locally.
- Local inference HTTP interfaces bind only to loopback.
- The application does not require a cloud AI account or external AI API.
- No telemetry or analytics are implemented.
- Runtime and model acquisition are separate setup operations that use HTTPS and pinned SHA-256 values.
- Normal application operation does not download runtime binaries or model weights.

A completely self-contained offline installation requires the private Python runtime and dependencies, llama.cpp binaries, and model weights to be included or otherwise installed before the first offline launch. That installer path is not yet complete.

## Storage

On Windows, application data is stored under `%LOCALAPPDATA%\\VaultOfKnownText`, including the SQLite database and downloaded model artifacts. Original documents remain in their user-selected locations. Removing an indexed document or deleting a library affects the local index/database, not the original source files.
