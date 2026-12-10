# Development

## Requirements

- Windows 10/11 x64
- Node.js 22 or compatible current LTS
- Python 3.12 for development and model acquisition
- Python 3.14.x x64 for private Python runtime staging during packaging
- Internet access to acquire pinned runtime/model artifacts before building

## Clone and install

    git clone https://github.com/d3NNEb/VaultOfKnownText.git
    cd VaultOfKnownText
    npm install
    py -3.12 -m pip install -r backend/requirements.txt

## Acquire the inference runtime and models

The runtime and model acquisition scripts download pinned artifacts and verify SHA-256 values before staging them.

    py -3.12 scripts/install_llama_runtime.py
    npm run models:install

The llama.cpp runtime is staged under runtime/cpu and runtime/cuda. The model downloader installs model files under %LOCALAPPDATA%\VaultOfKnownText\models. See [runtime/README.md](../runtime/README.md) for runtime details and CPU configuration.

The runtime lock identifies the exact upstream build and its release status. Review runtime/lock.json and the relevant upstream license/release notes before changing the pinned runtime. Do not silently replace pinned artifacts: update hashes and notices and validate both inference paths when changing the lock.

## Run from source

    npm run dev

On Windows, the development launcher uses py -3.12. Set VOKT_PYTHON to an explicit Python executable path if needed.

## Tests

Run the backend suite:

    py -3.12 -m unittest discover -s tests -v

Run Node tests and JavaScript syntax checks:

    npm test
    node --check electron/main/main.js
    node --check electron/preload/preload.js
    node --check electron/renderer/renderer.js

The backend suite is the primary automated regression suite. The current npm test command reports zero Node test cases; JavaScript syntax checks are separate checks. GitHub Actions runs backend tests, JavaScript checks, and private Python-runtime staging on Windows.

## Current application capabilities

- Electron desktop workspace with a secure preload bridge.
- Local Python backend communicating through newline-delimited JSON.
- SQLite libraries, document inventory, chunks, embeddings, conversations, source references, and persistent document exclusions.
- Read-only extraction for PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML.
- Metadata-aware chunking, SHA-256 change detection, transactional ingestion, and FTS5 indexing.
- Automatic embedding processing for manually added documents and watched-folder documents.
- Background watched-folder queue with sequential processing, unchanged-document detection, persistent exclusions, status reporting, and retry.
- Hybrid keyword/vector retrieval and grounded question answering with source references.
- Conversation history, library lifecycle operations, and follow-up context.
- llama.cpp generation and embedding servers, with CUDA and CPU runtime builds.
- Electron shutdown coordination that gives the backend time to stop its watcher and inference child processes, with a bounded Windows process-tree fallback.

## Build the Windows offline installer

The packaging pipeline stages all application runtime components and model weights before electron-builder runs.

### Build-machine prerequisites

1. Install Node.js 22 (or compatible current LTS).
2. Install Python 3.12 for development/model acquisition commands.
3. Install Python 3.14.x x64. The staging script accepts a 3.14.x x64 host interpreter and creates the pinned private Python 3.14.11 runtime included in the package.
4. Acquire the llama.cpp runtime and install model files using the commands above.
5. Confirm the current user's model directory contains the expected verified model files.

### Build

    npm run build

The build script runs these stages:

- runtime:install — stages the pinned llama.cpp CPU and CUDA runtime files.
- python:stage — creates the private Python runtime, installs backend dependencies, and runs a smoke test.
- models:stage — copies verified model files into resources/models for packaging.
- electron-builder — creates the Windows NSIS Web installer and companion package.

The source model files in %LOCALAPPDATA%\VaultOfKnownText\models are copied, not moved. Staging files under the repository are build artifacts and do not replace the user's source documents, application database, or installed model files.

### Output and distribution

The current build target is nsis-web. The matching files are written under:

    release\nsis-web\
      VaultOfKnownText-Setup-0.1.0.exe
      vaultofknowntext-0.1.0-x64.nsis.7z

**Both files are required.** Keep the setup executable and its matching .nsis.7z companion archive in the same directory. The setup executable checks for the local companion package and uses it when present; this allows installation without downloading the package. If the companion archive is missing, the web installer may attempt to download it and therefore requires network access.

A clean Windows installation using the two files with the network disconnected has been tested successfully. The installed application was also launched and used offline. When publishing a release, attach both files to the same GitHub Release and make it clear that they must be downloaded together.

### Release validation notes

- A successful build does not, by itself, prove the installer works. Test the actual setup executable with its companion archive.
- For an offline-install test, uninstall the previous application, disconnect the network, install using the two files side by side, launch the application, start the engine, and test document indexing and Q&A.
- Test CUDA on a supported NVIDIA system. CPU runtime support is included, but CPU-only performance and compatibility should be validated separately on representative hardware before making broad performance claims.
- Review the pinned llama.cpp build status and third-party license notices before changing or publishing a new runtime/model combination.
- Preserve the exact pair of installer artifacts produced by the same build. Do not mix a setup executable with an archive from a different build.

## Data safety

Indexing reads source files and stores extracted text, chunks, vectors, metadata, conversations, and exclusion records in the local application database. Removing a document removes its indexed application data and creates a library-scoped exclusion so a watched folder does not immediately re-add it. Explicitly selecting that same path through Add documents clears the exclusion and allows it to be indexed again.

Removing a document or deleting a library does not delete original source files. The model files in the user's application-data directory are also separate from the copies staged into the installer. Do not manually delete %LOCALAPPDATA%\VaultOfKnownText unless you intend to remove the local database, conversations, and downloaded model files.

## Architecture and troubleshooting

See [Architecture](ARCHITECTURE.md) for process boundaries, queue behavior, and retrieval/answering flow, and [runtime/README.md](../runtime/README.md) for runtime acquisition and CPU configuration.
