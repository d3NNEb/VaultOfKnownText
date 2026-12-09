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

M1 established the Electron shell, secure preload bridge, JSONL backend process, per-user data paths, and initial SQLite schema. M2 now adds a provider-neutral inference contract, an explicit provider registry, a selectable engine manager, and the first llama.cpp HTTP adapter. The model server process supervisor, packaged runtime, and model artifacts are still pending.

## Tests

Run the Python backend tests from the repository root:

\`\`\`powershell
py -3.12 -m unittest discover -s tests -v
\`\`\`

The GitHub Actions workflow runs the backend tests and JavaScript syntax checks on Windows.

## Packaging status

The electron-builder configuration is a starting point. A self-contained Windows release still needs a pinned private Python runtime, llama.cpp binaries, OCR assets, and verified model artifacts. Do not describe the installer as self-contained until those assets are included and an offline clean-machine test passes.
