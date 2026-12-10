# Local inference runtime

This directory contains build-time staged llama.cpp binaries. The acquisition
script is not part of normal application startup and the application never
downloads runtime binaries while running.

## Acquire the pinned Windows x64 runtime

From the repository root, run:

```powershell
py -3.12 scripts/install_llama_runtime.py
```

The script reads `runtime/lock.json`, downloads the pinned CUDA 12.4 backend,
matching CUDA runtime DLL, and CPU server archives, verifies each archive's
SHA-256 before extraction, rejects unsafe ZIP paths/symlinks, and stages the
CPU server distribution as the base for both backends. The CUDA backend DLL
and CUDA runtime DLLs are overlaid into a separate copy of that base, matching
the upstream release packaging layout. It stages:

- `runtime/cuda/llama-server.exe` plus its adjacent runtime files and CUDA DLLs
- `runtime/cpu/llama-server.exe` plus its adjacent runtime files

Verified archives are cached under `.cache/llama-runtime`. The cache is
re-hashed before reuse. Runtime binaries and downloaded archives are not
committed to Git.

After acquisition, inspect both builds:

```powershell
Push-Location runtime/cuda
.\llama-server.exe --version
.\llama-server.exe --list-devices
Pop-Location

Push-Location runtime/cpu
.\llama-server.exe --version
Pop-Location
```

The backend prefers CUDA. If CUDA server startup fails, it stops the partial
startup and retries using the CPU build with GPU offload set to zero. Both
server processes (generation and embeddings) use the same selected backend.

For an explicit CPU-only validation run, set this environment variable before
starting the app:

```powershell
$env:VOKT_INFERENCE_BACKEND = "cpu"
npm run dev
```

The setting is inherited by the Python backend and forces both generation and
embedding servers to use `runtime/cpu`; it does not change or delete model files,
indexed documents, embeddings, or source documents. Remove the override in the
same PowerShell session with:

```powershell
Remove-Item Env:VOKT_INFERENCE_BACKEND
```

The default `auto` mode continues to prefer CUDA and fall back to CPU. `cuda`
can be used to require CUDA explicitly. Actual GPU use and real model inference
still require validation on the target Windows machine.

Do not place user models here. Model artifacts are installed under the
per-user application data directory and are validated separately.


## Acquire the pinned model artifacts

From the repository root, run:

```powershell
npm run models:install
```

This explicitly downloads the generation and embedding GGUF files described by
`runtime/lock.json` and cross-checks their IDs, roles, and destination paths
against `models/manifest.json`. Downloads use HTTPS with normal certificate
validation. Interrupted transfers are resumed with HTTP byte ranges when the
server supports them. Each completed file must match its pinned SHA-256 before
it is atomically moved into the per-user application data directory:

- `%LOCALAPPDATA%\\VaultOfKnownText\\models\\llm\\answer-model.gguf`
- `%LOCALAPPDATA%\\VaultOfKnownText\\models\\embedding\\bge-small-en-v1.5-f16.gguf`

A verified existing model is not downloaded again. A checksum mismatch is
discarded and never installed. No model download is performed during normal
application startup.

## Stage the private Python runtime for packaging

The packaged Electron main process launches a private interpreter at
`resources/runtime/python/python.exe`; it does not use the user's installed
Python. The pinned embeddable Python 3.14.11 x64 archive and its SHA-256 are
recorded in `runtime/python-lock.json`.

On a Windows x64 build machine with any Python 3.14.x interpreter
installed (for example, 3.14.2), run:

```powershell
npm run python:stage
```

The staging script verifies the official archive size and SHA-256, extracts it
under the git-ignored `runtime/python` directory, installs the pinned backend
requirements into its private `Lib/site-packages`, configures the embedded
module search path, and runs an import smoke test. The staged directory is
included by the existing electron-builder `extraResources` rule.

The bundled interpreter remains pinned to Python 3.14.11; the host Python 3.14.x installation is used only to stage its dependencies; the existing developer
workflow and backend unit tests may continue to use Python 3.12. Do not treat
the packaged runtime as validated until the Windows CI staging job and a
packaged-app smoke test both pass.

## Stage model files into the offline installer

The installer can include the exact pinned GGUF model files. First acquire them
through the existing verified setup command:

```powershell
npm run models:install
```

Then stage verified copies from
`%LOCALAPPDATA%\\VaultOfKnownText\\models`:

```powershell
npm run models:stage
```

The staging script checks each model against the SHA-256 in
`runtime/lock.json`, copies it under the git-ignored `resources/models`
directory, verifies the copy, and includes the model manifest. It does not move,
delete, or modify the original installed model files.

The packaged backend prefers model files under its read-only installation
resources. Development runs continue to use the per-user model directory when
no bundled model is present.
