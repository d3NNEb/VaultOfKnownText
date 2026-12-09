# VaultOfKnownText

**A private, local document knowledge assistant for Windows.**

VaultOfKnownText turns a folder of personal documents into a searchable, conversational knowledge library. Add files or watch folders, let the local engine index them, and ask questions answered from your own documents with expandable source references.

> **Privacy by design:** document extraction, indexing, retrieval, and AI inference are designed to run locally. No cloud AI service or account is used for answering questions. Runtime and model artifacts are currently acquired separately during development setup; a self-contained offline installer is not yet available.

## What it does

- **Local document libraries** — organize indexed documents into separate libraries.
- **Multiple document formats** — PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML.
- **Hybrid search** — combines SQLite full-text search with local vector similarity.
- **Grounded Q&A** — ask questions across a library and receive answers with expandable source excerpts and document locations.
- **Conversation history** — revisit previous conversations and ask follow-up questions.
- **Watched folders** — recursively discover files, process them sequentially in the background, and keep the index synchronized as files are added, changed, or removed.
- **Local inference** — llama.cpp runs the generation and embedding models on the same computer.
- **GPU acceleration with CPU fallback** — CUDA is preferred when available; CPU inference is supported as a fallback.
- **Source-file safety** — indexing reads source files; removing indexed content or a library does not delete the original files.

## Privacy and offline operation

VaultOfKnownText is designed so your documents and questions stay on your computer:

- AI generation and embeddings use local GGUF models through llama.cpp.
- The inference servers bind to loopback interfaces.
- The application does not require a cloud AI account or API key.
- No telemetry or analytics are implemented.
- Normal document indexing, search, and Q&A do not require a cloud service.

**Setup caveat:** the current developer workflow downloads the llama.cpp runtime and model files explicitly, verifies their SHA-256 hashes, and stores them locally. The current repository does not yet provide a self-contained installer containing the private Python runtime, llama.cpp binaries, dependencies, and model weights. Do not assume a fresh installation can be completed without network access.

## Current status

The repository contains the working Electron desktop interface, Python backend, local inference integration, document ingestion and retrieval pipeline, watched-folder queue, and conversation workflows. Automated backend tests and JavaScript syntax checks run in GitHub Actions on Windows.

The project is still being prepared for its first packaged public release. The Windows installer and clean-machine offline installation path are not yet release-ready.

## Screens and workflow

1. Create or select a document library.
2. Add individual documents or register a folder to watch.
3. Let the background worker index documents and generate embeddings.
4. Open **Ask your vault**, ask a question, and inspect the source references attached to the answer.
5. Continue previous conversations or use the per-answer Explore actions to investigate a topic further.

Watched-folder indexing runs one document at a time. Failed documents expose a retry action; retrying a folder skips documents that have not changed.

## Technology

- **Desktop:** Electron, JavaScript, HTML, CSS
- **Backend:** Python 3.12, newline-delimited JSON process bridge
- **Storage:** SQLite, FTS5, locally persisted float32 embedding vectors
- **Inference:** llama.cpp with separate generation and embedding servers
- **Retrieval:** keyword search + cosine similarity + reciprocal-rank fusion

The backend is separated from the inference provider through an engine interface. llama.cpp is the currently implemented provider.

## Supported file types and limitations

| Format | Extension(s) | Notes |
|---|---|---|
| PDF | `.pdf` | Text-based PDFs; scanned/image-only PDFs require OCR, which is not currently included. |
| EPUB | `.epub` | E-book text and chapter structure. |
| Word | `.docx` | Word documents. |
| Plain text | `.txt` | Text files. |
| Markdown | `.md`, `.markdown` | Markdown text. |
| Rich Text | `.rtf` | RTF text extraction. |
| HTML | `.html`, `.htm` | HTML content. |

The current embedding model is English-focused. Retrieval quality depends on document text quality, chunking, model behavior, and whether relevant passages are present in the index. Citation validation ensures that cited source IDs exist; it is not a formal guarantee that every generated statement is entailed by its cited passage. Review source excerpts for important decisions.

## Development setup

### Requirements

- Windows 10/11 x64
- Node.js 22 or compatible current LTS
- Python 3.12
- Internet access for initial runtime/model acquisition

### Clone and install

```powershell
git clone https://github.com/d3NNEb/VaultOfKnownText.git
cd VaultOfKnownText
npm install
py -3.12 -m pip install -r backend/requirements.txt
```

### Acquire the local inference runtime and models

```powershell
py -3.12 scripts/install_llama_runtime.py
npm run models:install
```

Both acquisition paths verify pinned SHA-256 values before staging artifacts. Model downloads support resuming interrupted transfers. These are explicit setup steps; normal application use does not download models.

### Run the desktop application

```powershell
npm run dev
```

On Windows, the development launcher uses `py -3.12`. Set `VOKT_PYTHON` to an explicit Python executable if you need to select a different interpreter.

### Run tests

```powershell
npm test
py -3.12 -m unittest discover -s tests -v
```

See [Development](docs/DEVELOPMENT.md) for development workflows and [Architecture](docs/ARCHITECTURE.md) for process boundaries and data flow.

## Data location

On Windows, application data is stored under:

```text
%LOCALAPPDATA%\\VaultOfKnownText
```

This contains the SQLite database, downloaded model files, and application data. Your original source documents remain in their original locations.

## Repository layout

- `electron/` — Electron main process, secure preload bridge, and renderer
- `backend/` — Python backend, ingestion, retrieval, answering, and database
- `models/` — model manifest and metadata (model binaries are not committed)
- `runtime/` — pinned llama.cpp runtime lock and acquisition instructions
- `scripts/` — runtime and model acquisition tools
- `docs/` — architecture and development documentation
- `tests/` — automated backend tests

## License

VaultOfKnownText is released under the [MIT License](LICENSE).

The bundled/downloaded inference runtime and model artifacts are third-party components with their own licenses and attribution requirements. See `runtime/lock.json` and `models/manifest.json` for the pinned component metadata. The application license does not replace those component licenses.
