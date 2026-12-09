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

M1 established the Electron shell, secure preload bridge, JSONL backend process, per-user data paths, and initial SQLite schema. M2 added the provider-neutral inference contract, llama.cpp adapter, supervised CUDA/CPU servers, and pinned model acquisition; local chat and embedding inference have now been validated. M3 begins read-only document extraction for PDF, EPUB, DOCX, TXT, Markdown, RTF, and HTML. Database ingestion, chunking, vector indexing, and retrieval are not yet wired up.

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
