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

M1 established the Electron shell, secure preload bridge, JSONL backend process, per-user data paths, and initial SQLite schema. M2 added the provider-neutral inference contract, llama.cpp adapter, supervised CUDA/CPU servers, and pinned model acquisition; local chat and embedding inference have now been validated. M3 implements read-only extraction for PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML. M4 adds metadata-aware paragraph chunking, SHA-256 change detection, transactional chunk persistence, FTS5 trigger indexing, and JSONL commands for library/document management. M5 adds batched embedding generation through the selected inference provider, float32 vector persistence in SQLite, coverage reporting, and JSONL embedding commands. M6 adds hybrid retrieval: SQLite FTS5 keyword search and cosine-similarity vector search are fused with reciprocal-rank fusion, returning source paths, document names, chunk text, and page/chapter metadata through the `library_search` JSONL command.  M7 adds grounded answer generation over retrieved passages, source-marker validation, fail-closed abstention when the model returns no valid citation, and persistence of conversation messages and cited chunk references. The JSONL command is `library_ask`. Folder monitoring and UI integration remain future work.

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
