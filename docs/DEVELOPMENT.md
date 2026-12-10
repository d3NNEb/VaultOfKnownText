# Development

## Requirements

- Windows 10/11 x64
- Node.js 22 or compatible current LTS
- Python 3.12
- Internet access for initial runtime/model acquisition

## Clone and install

```powershell
git clone https://github.com/d3NNEb/VaultOfKnownText.git
cd VaultOfKnownText
npm install
py -3.12 -m pip install -r backend/requirements.txt
```

## Acquire the inference runtime and models

The runtime and model acquisition scripts are explicit development/setup operations. They download pinned artifacts and verify SHA-256 before staging them.

```powershell
py -3.12 scripts/install_llama_runtime.py
npm run models:install
```

Runtime archives are staged under `runtime/cpu` and `runtime/cuda`. Model files are installed under `%LOCALAPPDATA%\\VaultOfKnownText\\models`. See [runtime/README.md](../runtime/README.md) for details and the CPU override.

The current llama.cpp lock file marks its upstream build as a prerelease candidate. Do not treat the pinned runtime as production-approved until the lock is reviewed and CUDA/CPU inference round trips are validated on target Windows systems.

## Run

```powershell
npm run dev
```

On Windows, the development launcher uses `py -3.12`. Set `VOKT_PYTHON` to an explicit Python executable path if needed.

## Tests

Run JavaScript tests and syntax checks:

```powershell
npm test
node --check electron/main/main.js
node --check electron/preload/preload.js
node --check electron/renderer/renderer.js
```

Run backend tests:

```powershell
py -3.12 -m unittest discover -s tests -v
```

GitHub Actions runs backend tests and JavaScript syntax checks on Windows.

## Current application capabilities

- Electron desktop workspace with a secure preload bridge.
- Local Python backend communicating through newline-delimited JSON.
- SQLite libraries, document inventory, chunks, embeddings, conversations, and source references.
- Read-only extraction for PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML.
- Metadata-aware chunking, SHA-256 change detection, transactional ingestion, and FTS5 indexing.
- Batched local embeddings persisted as float32 vectors.
- Hybrid keyword/vector retrieval and grounded question answering with source references.
- Conversation history, library lifecycle operations, and follow-up context.
- Background watched-folder queue with sequential processing, status reporting, and retry.
- CUDA-preferred llama.cpp runtime with CPU fallback configuration.

## Packaging and release readiness

The packaging pipeline now has explicit staging steps for the private Python runtime, llama.cpp runtime, and verified local model files. The complete installer is still not release-ready until those staging steps, packaged launch, CPU/CUDA inference, and a clean-machine offline installation are validated.

The packaged Electron main process expects `runtime\\python\\python.exe` and launches the Python backend from the packaged resources directory. The runtime acquisition script stages llama.cpp CPU/CUDA binaries. The new Python staging script creates the private Python runtime under `runtime/python` and installs backend requirements into it. The model staging script copies verified local model files into `resources/models` for inclusion in the installer.

The build configuration includes `resources/models` when the model staging step has populated it. The packaged backend prefers those read-only bundled model files; development runs continue to use the per-user model directory. Therefore:

- A successful development run does not prove that the packaged application can start.
- A successful electron-builder build does not prove that the installer is self-contained.
- The build machine must have Python 3.14.x x64 for private runtime staging and verified model files installed under the current user's application data directory.
- The current runtime lock is marked as a candidate and references a prerelease llama.cpp build.

Do not publish a release installer or describe it as fully offline until private Python staging, model staging, approved llama.cpp binaries, third-party notices, a packaged launch, and a clean-machine offline test are complete.

## Data safety

Indexing reads source files and stores extracted text, chunks, vectors, and metadata in the local application database. Removing a document or library removes indexed application data; it does not delete the original source file. Do not manually delete the application data directory unless you intend to remove the local database, conversations, and downloaded model files.

## Architecture and troubleshooting

See [Architecture](ARCHITECTURE.md) for process boundaries and the retrieval/answering flow, and [runtime/README.md](../runtime/README.md) for runtime acquisition and CPU-only validation.
