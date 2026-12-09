# Local inference runtime

This directory is the packaged location for the verified Windows llama.cpp
runtime. The application expects `llama-server.exe` here, alongside every
runtime DLL required by the selected build.

The runtime is intentionally not committed as an unverified binary archive.
Before a release is produced, the build-time acquisition step must download a
pinned upstream release, verify its SHA-256, extract the Windows x64 CUDA
server files and matching CUDA runtime DLL package into this directory, and
record the upstream tag, asset URLs, sizes, and hashes in the runtime lock
manifest.

Do not place user models here. Model artifacts are installed under the
per-user application data directory and are validated separately.
