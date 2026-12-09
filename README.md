# VaultOfKnownText

An offline-first Windows desktop knowledge assistant. Index local documents, ask questions across the collection, and receive answers grounded in cited source passages.

**Status:** Early development. The desktop/backend foundation, SQLite database, provider abstraction, supervised llama.cpp CUDA/CPU runtime, pinned runtime acquisition, and resumable SHA-256-verified model downloader are in place. Local model chat and embedding inference have been validated on the development machine. Read-only text extractors, metadata-aware chunking, SHA-256 change detection, transactional SQLite ingestion, FTS5 indexing, batched local embedding persistence, and hybrid keyword/semantic retrieval with source-location results are implemented for PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML. Embeddings are stored as little-endian float32 vectors with dimension metadata. Grounded local answer generation with citation validation, same-library follow-up context, persisted conversation/source records, conversation history retrieval, and library lifecycle management is implemented through the backend JSONL API. Registered folders can now be scanned recursively, incrementally synchronized, re-indexed when files change, cleaned up when files are deleted, and monitored by a local polling worker; newly indexed documents are embedded automatically whenever the local inference engine is ready. Desktop UI integration is still in progress.

## Product goals

- Operate entirely offline after installation.
- Keep source documents on the user's computer and never modify them.
- Index a small, mixed-format personal document library.
- Answer strictly from retrieved document evidence and abstain when evidence is insufficient.
- Cite source documents and page/chapter locations.
- Monitor selected folders and incrementally update the index.
- No telemetry, analytics, cloud accounts, or external API calls.

## Planned stack

- Electron + JavaScript desktop application
- Python backend communicating through newline-delimited JSON (JSONL)
- SQLite with FTS5 and locally stored embedding vectors
- A provider-neutral inference interface with llama.cpp as the first and currently only engine provider
- Local GGUF generation and embedding models through the selected provider
- PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML extraction
- Paragraph-aware chunking with source metadata preservation
- Transactional document ingestion, SHA-256 change detection, and SQLite FTS5 indexing
- Batched local embedding generation and transactional float32 vector persistence
- Hybrid retrieval combining FTS5 keyword ranking and vector cosine similarity with reciprocal-rank fusion
- Grounded local Q&A using retrieved passages, source-marker validation, abstention on uncited answers, and persisted conversations/citations
- Local polling-based folder monitoring with incremental indexing and automatic embedding

## Development prerequisites

- Windows 10/11 x64
- Node.js LTS and npm
- Python 3.12

## Install backend dependencies and run

Install the pinned document-extraction dependencies once:

```powershell
py -3.12 -m pip install -r backend/requirements.txt
```

Then run the development shell:

```powershell
npm install
npm run dev
```

On Windows, the development launcher uses `py -3.12`. Set `VOKT_PYTHON` to an explicit Python executable path if needed.

## Acquire the local inference models

After acquiring the pinned llama.cpp runtime with `npm run runtime:install`, download the generation and embedding models with:

```powershell
npm run models:install
```

The model downloader installs verified files under `%LOCALAPPDATA%\\VaultOfKnownText`. It supports resuming interrupted downloads and never installs a model until its pinned SHA-256 matches. This is an explicit setup command; normal application startup does not download models.

## Repository layout

- `electron/` — Electron main process, preload bridge, and renderer
- `backend/` — Python backend and SQLite schema
- `models/` — model manifest and attribution notes; binary weights are not committed
- `resources/` — packaged runtimes and native executables
- `installer/` — Windows installer configuration
- `docs/` — architecture and development notes
- `tests/` — automated tests

## Packaging

The initial electron-builder configuration is a development starting point. A self-contained offline installer is not yet available. It will require a pinned private Python runtime, compatible llama.cpp binaries, OCR assets, and explicitly pinned, license-verified model artifacts. The installed application must never download models.

## License

MIT. See [LICENSE](LICENSE).


## Watched folders (backend API)

Register a folder with a library. Registration immediately performs a scan; subfolders are included by default:

```json
{"type":"folder_add","library_id":1,"path":"C:\\Users\\YourUser\\Documents\\Research","recursive":true}
```

The response reports discovered, indexed, unchanged, embedded, pending-embedding, deleted, and error counts, and starts background monitoring automatically. Registered folders are also monitored automatically when the backend next starts. Files are never moved or modified. If the local inference engine is ready, new or changed files are embedded during synchronization; otherwise they remain indexed with embeddings pending until a later sync while the engine is ready.

Monitoring starts automatically after folder registration and when the backend starts with registered folders. You can also start or adjust the polling interval explicitly (default: 30 seconds; allowed range: 5–3600 seconds):

```json
{"type":"folder_watch_start","interval_seconds":30}
{"type":"folder_watch_status"}
{"type":"folder_watch_stop"}
```

Other folder commands are `folder_list`, `folder_sync`, and `folder_remove`. Removing a watch retains the documents already indexed from that folder. A complete scan removes index entries for files that have been deleted from disk. If the watched root is unavailable or directory traversal reports errors, the sync preserves existing index entries rather than treating inaccessible files as deleted.


## Conversations and library management (backend API)

Follow-up questions use up to the 12 most recent user/assistant messages from the same conversation as context. The current turn must still cite only its own newly retrieved source passages; prior messages are context, not evidence. Conversations are scoped to a library and cannot be continued from another library.

List and load conversation history, including the source excerpts and document locations cited by each assistant message:

```json
{"type":"conversation_list","library_id":1}
{"type":"conversation_get","library_id":1,"conversation_id":"CONVERSATION_ID"}
```

Continue a conversation by passing its returned ID to `library_ask`:

```json
{"type":"library_ask","library_id":1,"conversation_id":"CONVERSATION_ID","question":"What did you mean by that?","limit":6}
```

Rename or delete a library:

```json
{"type":"library_rename","library_id":1,"name":"Survival Research"}
{"type":"library_delete","library_id":1}
```

Deleting a library permanently removes its indexed documents, chunks, embeddings, watched-folder registrations, conversations, messages, and citation records from the local database. It never deletes or modifies the original source files on disk. This operation is irreversible; confirm the library ID before sending the delete command.
