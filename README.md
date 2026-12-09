# VaultOfKnownText

An offline-first Windows desktop knowledge assistant. Index local documents, ask questions across the collection, and receive answers grounded in cited source passages.

**Status:** Early development. Milestone 1 establishes the desktop shell, private Python backend process, and local database foundation. Document ingestion, retrieval, and inference are not yet implemented.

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
- Watchdog-based folder monitoring

## Development prerequisites

- Windows 10/11 x64
- Node.js LTS and npm
- Python 3.12

## Run the current development shell

```powershell
npm install
npm run dev
```

On Windows, the development launcher uses `py -3.12`. Set `VOKT_PYTHON` to an explicit Python executable path if needed.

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
