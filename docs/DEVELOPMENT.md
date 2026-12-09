# Development

## Requirements

- Windows 10/11 x64
- Node.js LTS
- Python 3.12
- Pinned extraction dependencies from `backend/requirements.txt`

## Run

```powershell
npm install
npm run dev
```

On Windows, the development launcher uses `py -3.12`. Set `VOKT_PYTHON` to an explicit interpreter path if needed. Install backend dependencies with `py -3.12 -m pip install -r backend/requirements.txt`.

## Current milestone

M1 established the Electron shell, secure preload bridge, JSONL backend process, per-user data paths, and initial SQLite schema. M2 added the provider-neutral inference contract, llama.cpp adapter, supervised CUDA/CPU servers, and pinned model acquisition; local chat and embedding inference have now been validated. M3 implements read-only extraction for PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML. M4 adds metadata-aware paragraph chunking, SHA-256 change detection, transactional chunk persistence, FTS5 trigger indexing, and JSONL commands for library/document management. M5 adds batched embedding generation through the selected inference provider, float32 vector persistence in SQLite, coverage reporting, and JSONL embedding commands. M6 adds hybrid retrieval: SQLite FTS5 keyword search and cosine-similarity vector search are fused with reciprocal-rank fusion, returning source paths, document names, chunk text, and page/chapter metadata through the `library_search` JSONL command.  M7 adds grounded answer generation over retrieved passages, source-marker validation, fail-closed abstention when the model returns no valid citation, and persistence of conversation messages and cited chunk references. The JSONL command is `library_ask`. M8 adds watched-folder registration, incremental synchronization, automatic embedding when the local engine is ready, stale-document cleanup after complete scans, and a background polling worker. M9 adds library-scoped conversation history and follow-up context, conversation/source retrieval, library rename/delete operations, and a schema migration that preserves legacy conversations when there is exactly one library. Desktop UI integration remains future work.

## Tests

Install the pinned extraction dependencies first, then run the Python backend tests from the repository root:

```powershell
py -3.12 -m pip install -r backend/requirements.txt
```



\`\`\`powershell
py -3.12 -m unittest discover -s tests -v
\`\`\`

The GitHub Actions workflow runs the backend tests and JavaScript syntax checks on Windows.

## Packaging status

The electron-builder configuration is a starting point. A self-contained Windows release still needs a pinned private Python runtime, llama.cpp binaries, OCR assets, and verified model artifacts. Do not describe the installer as self-contained until those assets are included and an offline clean-machine test passes.

## Hybrid retrieval smoke test

Start the backend and inference runtime, then send a library search request:

```json
{"type":"engine_start"}
{"type":"library_search","request_id":"search-1","library_id":1,"query":"your question about the documents","limit":8}
```

The response contains ranked chunks with their document path, filename, chunk index, heading, page/chapter location, FTS5 rank, semantic rank, and fused relevance score. Semantic ranking requires that the library's chunks have embeddings generated with the currently selected embedding model. If stored vector dimensions do not match the active model, re-embed the library.


## Grounded question-answering smoke test

Start the backend, then start the local inference servers. Ask a question against a library whose documents have already been ingested and embedded:

```json
{"type":"engine_start"}
{"type":"library_ask","request_id":"ask-1","library_id":1,"question":"What does the library say about the subject?","limit":6}
```

The response includes a conversation ID, answer, abstention flag, and cited source records. Each source includes its original file path, chunk index, and page/chapter metadata where available. Pass the returned `conversation_id` with a later `library_ask` request to continue storing messages in the same conversation.

The answer layer validates source markers against the passages supplied to the model. If the model returns no valid source marker, or cites an unknown source ID, the application replaces the response with a fixed abstention. This is a guardrail, not a formal proof that every claim in a cited answer is entailed by its source; review answers against the returned excerpts.


## Watched-folder smoke test

Start the backend and local inference engine, then register the folder for a library. Registration performs the initial recursive scan and embeds new/changed documents if the engine is ready:

```json
{"type":"engine_start"}
{"type":"folder_add","library_id":1,"path":"C:\\Users\\YourUser\\Documents\\Research","recursive":true}
```

Folder registration starts background polling automatically, and registered folders are monitored again when the backend restarts. To inspect the worker or explicitly configure its polling interval (default 30 seconds; minimum 5 seconds):

```json
{"type":"folder_watch_start","interval_seconds":30}
{"type":"folder_watch_status"}
```

The watcher scans enabled folders on each interval. It skips unchanged files, re-ingests changed files in place, creates embeddings when needed, and removes indexed records for files absent from a complete scan. It does not delete source files. If the root folder is unavailable or traversal reports errors, it does not purge existing indexed documents. Use `folder_sync` for a manual scan, `folder_list` to inspect registrations, `folder_remove` to stop monitoring while retaining indexed documents, and `folder_watch_stop` to stop polling.

Folder synchronization is serialized, and inference operations share a lock so background embedding does not overlap chat or search embedding requests. Monitoring runs inside the backend process, stops when that process exits, and automatically resumes on the next backend startup when enabled folder registrations exist.


## Conversation and library management smoke test

Use the `conversation_id` returned by the first `library_ask` for follow-up questions. The backend passes up to the 12 most recent user/assistant messages into the model as context, while requiring factual citations to refer only to the current turn's retrieved passages.

```json
{"type":"library_ask","library_id":1,"question":"What does the document say about water collection?","limit":6}
{"type":"library_ask","library_id":1,"conversation_id":"CONVERSATION_ID_FROM_FIRST_RESPONSE","question":"Can you explain the second method in more detail?","limit":6}
{"type":"conversation_list","library_id":1}
{"type":"conversation_get","library_id":1,"conversation_id":"CONVERSATION_ID_FROM_FIRST_RESPONSE"}
```

The conversation list returns titles, timestamps, and message counts. Conversation retrieval returns ordered messages and each assistant message's saved citation details, including the original document path, chunk index, heading, page/chapter metadata, and excerpt where the cited chunk still exists.

Rename a library with `library_rename`. `library_delete` permanently removes the selected library's indexed data, watched-folder registrations, and conversations from SQLite, but does not touch original source files. Treat it as an irreversible operation and verify the library ID before use.
