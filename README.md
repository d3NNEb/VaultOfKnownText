# VaultOfKnownText

**A private, fully local document knowledge assistant for Windows.**

VaultOfKnownText turns your documents into a searchable, conversational knowledge library. Add individual files or watch folders, let the local engine index and embed them, and ask questions answered using your documents, the model’s built-in general knowledge, or both—with each source clearly distinguished.

> **Your documents stay on your computer.** Document extraction, indexing, embeddings, search, and AI answers run locally using bundled software and models. No cloud AI account, API key, or online service is required for normal use.

## Features

- **Local document libraries** — organize indexed documents into separate libraries.
- **Multiple document formats** — PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML.
- **Automatic processing** — manually added documents and watched-folder documents are queued for embedding automatically when the local engine is ready.
- **Watched folders** — recursively discover new and changed files and synchronize the index in the background.
- **Persistent exclusions** — removing a document from the index keeps it excluded from watched-folder scans until you explicitly add it again.
- **Hybrid search** — combines SQLite full-text search with local vector similarity.
- **Dual-source Q&A** — combine retrieved document evidence with the generation model’s built-in general knowledge, or choose **Documents Only** for strict document-grounded answers.
- **Clear answer provenance** — document-backed answers retain expandable source excerpts and locations; model-generated general knowledge is separately labeled and has no document-source controls.
- **Conversation history** — revisit previous conversations and ask follow-up questions.
- **Local inference** — llama.cpp runs separate generation and embedding servers on the same computer.
- **GPU acceleration and CPU support** — the runtime includes CUDA and CPU builds; CUDA is preferred when available.
- **Source-file safety** — indexing reads source files. Removing an indexed document or library does not delete original files.

## Offline operation after setup

The Windows installer includes the application, a private Python runtime, and its backend dependencies. The larger llama.cpp inference runtimes and GGUF model weights are downloaded automatically the first time you launch the app.

The installer is distributed as **two files that must be kept together in the same folder**:

1. VaultOfKnownText-Setup-0.1.0.exe
2. vaultofknowntext-0.1.0-x64.nsis.7z

The setup executable uses the companion archive as its local installation package when the two files are side by side. Keep both files together during installation.

**An internet connection is required for first-launch setup.** The app downloads the pinned CUDA runtime, CPU fallback runtime, CUDA support libraries, generation model, and embedding model. Downloads are SHA-256 verified, and interrupted downloads can resume when you retry setup. Components are stored under:

    %LOCALAPPDATA%\VaultOfKnownText

After setup completes, document processing, indexing, search, embeddings, and AI answers run entirely on the device. The app does not need internet access for normal use.

## First launch and workflow

1. Install using the setup executable with its companion .nsis.7z archive in the same folder.
2. Launch VaultOfKnownText. The first launch prepares the private Python runtime, downloads the inference runtimes and models, and verifies every component. Progress is shown on screen; retrying resumes supported interrupted downloads.
3. After setup finishes, create or select a library.
4. Add individual documents or register a folder to watch.
5. Documents are processed automatically; there is no separate Generate embeddings step.
6. Open **Ask your vault** and choose **Documents + General Knowledge** or **Documents Only**. The default combines both knowledge sources while clearly separating them in the answer.
7. Inspect expandable source references for the document section; general-knowledge content is labeled as model-generated and is not verified against your library.
8. Continue previous conversations or start a new one.

Watched-folder processing runs sequentially. Unchanged documents that already have embeddings are left alone during subsequent scans. Failed documents can be retried. Removing a document removes its indexed content but leaves the original file untouched; a persistent exclusion prevents a watched folder from immediately adding it again. Explicitly selecting that file through **Add documents** adds it back.

## Privacy and data safety

- AI generation and embeddings use local GGUF models through llama.cpp.
- Inference servers bind to loopback interfaces.
- The application does not require a cloud AI account or API key.
- No telemetry or analytics are implemented.
- Normal document indexing, search, and Q&A do not require a network connection.
- Original source files remain in their original locations. Removing an indexed document or deleting a library affects the local index/database, not the source files.

On Windows, application data is stored under:

    %LOCALAPPDATA%\VaultOfKnownText

This contains the SQLite database, model files, and application data. Back up this directory if you want to preserve your local libraries, conversations, and index.

## Technology

- **Desktop:** Electron, JavaScript, HTML, CSS
- **Backend:** Python 3.12 in development; private Python 3.14.11 runtime in packaged builds
- **Storage:** SQLite, FTS5, locally persisted float32 embedding vectors
- **Inference:** llama.cpp with separate generation and embedding servers
- **Retrieval:** keyword search + cosine similarity + reciprocal-rank fusion

The backend is separated from the inference provider through an engine interface. llama.cpp is the currently implemented provider.

## Supported file types and limitations

| Format | Extension(s) | Notes |
|---|---|---|
| PDF | .pdf | Text-based PDFs; scanned/image-only PDFs require OCR, which is not included. |
| EPUB | .epub | E-book text and chapter structure. |
| Word | .docx | Word documents. |
| Plain text | .txt | Text files. |
| Markdown | .md, .markdown | Markdown text. |
| Rich Text | .rtf | RTF text extraction. |
| HTML | .html, .htm | HTML content. |

The current embedding model is English-focused. Retrieval quality depends on document text quality, chunking, model behavior, and whether relevant passages are present in the index. Citation validation ensures that cited source IDs exist; it is not a formal guarantee that every generated statement is entailed by its cited passage. Review source excerpts for important decisions.

A CPU fallback runtime is included when CUDA is unavailable. The CUDA path has been exercised on the developer's NVIDIA system; separate CPU-only hardware compatibility and performance validation remains outstanding.

## Development

### Requirements

- Windows 10/11 x64
- Node.js 22 or compatible current LTS
- Python 3.12 for development and model acquisition
- Python 3.14.x x64 for packaging the private Python runtime
- Internet access to stage the private Python bootstrap when building; end users need internet for first-launch runtime/model setup

### Clone and install

    git clone https://github.com/d3NNEb/VaultOfKnownText.git
    cd VaultOfKnownText
    npm install
    py -3.12 -m pip install -r backend/requirements.txt

### Acquire runtime and models

    py -3.12 scripts/install_llama_runtime.py
    npm run models:install

These commands acquire the pinned llama.cpp runtime and model files. Downloads are verified against SHA-256 values. The model downloader supports resuming interrupted transfers.

### Run from source

    npm run dev

On Windows, the development launcher uses py -3.12. Set VOKT_PYTHON to an explicit Python executable if needed.

### Build the Windows installer

Install Python 3.14.x x64, then run:

    npm run build

The build stages the private Python runtime and backend dependencies, then packages the small application installer. The llama.cpp runtime archives and GGUF model weights are acquired by the installed application during first launch, not copied into the installer. Output is written to release\nsis-web\. Distribute the setup executable and matching .nsis.7z companion archive together.

See [Development](docs/DEVELOPMENT.md) for detailed build steps and [Architecture](docs/ARCHITECTURE.md) for process boundaries and data flow.

### Tests

    py -3.12 -m unittest discover -s tests -v
    npm test

The Python suite covers backend behavior. GitHub Actions also runs JavaScript syntax checks, stages and smoke-tests the private Python bootstrap, and builds the lightweight Windows installer. The Node test command currently reports zero Node test cases; it should not be interpreted as a substitute for the backend suite.

## Repository layout

- electron/ — Electron main process, secure preload bridge, and renderer
- backend/ — Python backend, ingestion, retrieval, answering, and database
- models/ — model manifest and metadata (model binaries are not committed)
- runtime/ — pinned llama.cpp runtime lock and acquisition instructions
- scripts/ — runtime, model acquisition, and packaging-stage tools
- docs/ — architecture and development documentation
- tests/ — automated backend tests

## License

VaultOfKnownText is released under the [MIT License](LICENSE).

The bundled inference runtime and model artifacts are third-party components with their own licenses and attribution requirements. See runtime/lock.json and models/manifest.json for pinned component metadata. The application license does not replace those component licenses.
