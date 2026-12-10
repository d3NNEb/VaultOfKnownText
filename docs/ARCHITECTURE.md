# Architecture

## Process boundaries

- Electron main process owns the window and Python backend child-process lifecycle.
- The renderer is sandboxed and communicates only through the preload bridge.
- Python backend communicates with Electron through newline-delimited JSON on stdin/stdout.
- Backend owns SQLite, extraction, indexing, retrieval, folder monitoring, and inference orchestration.
- The backend depends on a provider-neutral InferenceEngine contract. A registry selects one provider for the application session; llama.cpp is the currently implemented provider.
- The llama.cpp provider communicates with local OpenAI-compatible chat and embeddings endpoints. Generation and embedding use separate server instances managed as one provider/runtime family.
- The process supervisor launches inference servers without a shell, validates loopback-only health URLs, waits for readiness, captures bounded diagnostics, detects early exits, and performs bounded shutdown.
- On application quit, Electron asks the Python backend to shut down and waits for it to exit. This gives the backend an opportunity to stop the folder watcher and inference servers cleanly. On Windows, a bounded process-tree termination is used as a fallback if shutdown does not complete within the configured timeout.
- Development runs use the configured Python 3.12 interpreter. Packaged Windows builds include a private Python 3.14.11 bootstrap and backend dependencies; llama.cpp runtime files and model weights are acquired by the first-run setup.

## First-launch setup lifecycle

1. Electron opens the startup screen and does not start the Python backend yet.
2. The main process verifies the Python bootstrap ZIP against its generated size/SHA-256 manifest and extracts it under %LOCALAPPDATA%\\VaultOfKnownText\\runtime\\python.
3. The embedded Python path configuration is updated to import the packaged backend and setup scripts; an import smoke test validates the private interpreter and extraction dependencies.
4. The first-run setup process downloads the pinned llama.cpp CUDA archive, CUDA support DLL archive, and CPU fallback archive. Each archive is verified before safe extraction and installation under the per-user runtime directory.
5. The setup process downloads the pinned generation and embedding GGUF files into the per-user model directory. Existing verified files are reused; interrupted model/runtime downloads retain partial data for supported resume.
6. A setup-ready marker is written atomically only after all runtime executables and model files are present and verified.
7. Electron starts the Python backend and local inference engine. Later launches validate the private Python runtime and ready marker and do not repeat downloads.

The first launch requires an internet connection. Once setup is complete, all normal document and inference workflows run locally and do not require network access. Setup failures leave partial downloads available for retry and do not delete the database, indexed content, conversations, original source files, or existing model files.

## Data flow and automatic processing

1. A user adds individual files or registers a watched folder.
2. Explicitly added files are ingested into the selected library. If the inference engine is ready, embeddings are generated automatically; otherwise eligible documents remain queued until the engine starts.
3. Folder inventory discovers supported files and creates or updates visible document records.
4. A single background worker scans watched folders and processes documents sequentially.
5. The worker checks file identity/fingerprint and embedding completeness before scheduling work. Unchanged documents with complete embeddings are not re-embedded on every scan or application restart.
6. Extractors produce normalized text and source-location metadata.
7. Chunking creates overlapping passages while retaining page, chapter, and heading metadata.
8. The local embedding model creates vectors for the document chunks.
9. SQLite stores documents, chunks, vectors, status, and FTS5 entries.
10. Query processing combines lexical and semantic retrieval using reciprocal-rank fusion.
11. The local generation model answers using retrieved passages and returns source markers.
12. The application validates source IDs and persists conversation messages and source references.

## Document removal and exclusions

Removing a document deletes its indexed document/chunk/embedding records from the selected library, but does not delete the original source file. The database records a library-scoped exclusion for the removed path.

Watched-folder inventory and synchronization filter excluded paths, so a removed file is not automatically re-added simply because it remains inside a watched folder. The exclusion persists across application restarts. When the user explicitly selects the same file through Add documents, the explicit-ingest path clears the exclusion and permits re-indexing.

Deleting a library cascades its library-owned records, including its exclusions.

## Grounding and citations

The answer prompt instructs the model to use retrieved passages as evidence, treat document text as untrusted content, and abstain when evidence is insufficient. The application validates that source markers resolve to passages retrieved for the current turn. Conversation history may provide follow-up context, but prior conversation messages are not evidence for the current turn.

Source-ID validation is not a formal entailment check. A valid citation marker does not mathematically prove that every generated statement is supported by its cited passage; users should inspect source excerpts, especially for important decisions.

## Local processing and network behavior

- Document extraction, chunking, indexing, retrieval, embeddings, and answer generation run locally.
- Local inference HTTP interfaces bind only to loopback.
- The application does not require a cloud AI account or external AI API.
- No telemetry or analytics are implemented.
- Runtime and model acquisition uses HTTPS and pinned SHA-256 values.
- The installer contains the private Python bootstrap and application code. The first-launch setup downloads the llama.cpp CPU/CUDA runtime archives and model weights into the per-user data directory.
- Runtime archives are cached and verified before extraction; model downloads use resumable partial files and atomic installation. The ready marker is written only after all required components pass verification.
- First launch requires internet access. Normal application operation after setup does not download runtime binaries or model weights and does not require an internet connection.

The Windows NSIS Web installer is distributed as a setup executable plus its matching .nsis.7z companion package. When both files are placed in the same directory, the setup executable can use the local package rather than downloading it. The two files must be distributed together for installation.

## Storage

On Windows, application data is stored under %LOCALAPPDATA%\VaultOfKnownText, including the SQLite database, downloaded llama.cpp runtime files, private Python runtime, model files, download cache, and setup marker. Original documents remain in their user-selected locations. Removing an indexed document or deleting a library affects the local index/database, not the original source files.

## Operational limitations

- Scanned/image-only PDFs require OCR; OCR is not currently included.
- The embedding model is English-focused.
- Citation validation checks source identifiers, not semantic entailment.
- CPU inference is available through the bundled CPU runtime, but speed depends on processor and memory. Validate on the target hardware before setting performance expectations.
- Shutdown waits for backend cleanup and uses a bounded Windows process-tree fallback. The exact shutdown duration can vary with active inference and watcher work.
