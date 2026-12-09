# Development

## Requirements

- Windows 10/11 x64
- Node.js LTS
- Python 3.12

## Run

```powershell
npm install
npm run dev
```

On Windows, the development launcher uses `py -3.12`. Set `VOKT_PYTHON` to an explicit interpreter path if needed.

## Current milestone

M1 establishes the Electron shell, secure preload bridge, JSONL backend process, per-user data paths, and initial SQLite schema. Document ingestion, embeddings, model inference, and folder watching are not yet implemented.

## Tests

Run the Python backend tests from the repository root:

\`\`\`powershell
py -3.12 -m unittest discover -s tests -v
\`\`\`

The GitHub Actions workflow runs the backend tests and JavaScript syntax checks on Windows.

## Packaging status

The electron-builder configuration is a starting point. A self-contained Windows release still needs a pinned private Python runtime, llama.cpp binaries, OCR assets, and verified model artifacts. Do not describe the installer as self-contained until those assets are included and an offline clean-machine test passes.
