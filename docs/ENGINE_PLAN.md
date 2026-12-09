# M2 — Local AI Engine Plan

## Goal

Add local text generation and semantic embeddings without introducing a cloud dependency or a large Python ML stack. The application must remain usable on supported Windows x64 systems without an NVIDIA GPU.

## Runtime architecture

- Keep retrieval and answer-generation code dependent on the provider-neutral `InferenceEngine` interface, not llama.cpp-specific code.
- Select one registered provider through `EngineManager`. The registry is explicit; it does not dynamically import arbitrary modules. A future provider can be added by implementing the interface and registering a factory.
- The first and only currently registered provider is `llama_cpp`.
- Use the official `llama.cpp` runtime as a separately supervised child process.
- Bind every inference server explicitly to `127.0.0.1`; never bind to `0.0.0.0`.
- Use the OpenAI-compatible `/v1/chat/completions` endpoint for generation and `/v1/embeddings` for vector generation.
- Keep model paths, process arguments, ports, and health state under backend control. The renderer must not choose arbitrary executable paths or URLs.
- Use a separate inference process for the generation model and embedding model initially. This keeps model configuration and failures isolated; later profiling can determine whether router mode is worthwhile.
- Supervise startup, readiness, stderr, unexpected exit, graceful shutdown, and forced termination. A process being spawned is not equivalent to a model being ready.

## Implementation status

- [x] Provider-neutral inference interface and explicit registry.
- [x] llama.cpp HTTP adapter for chat, embeddings, and health checks.
- [x] Generic child-process supervisor with loopback health URL validation, startup timeout, early-exit detection, bounded stderr capture, group rollback, and graceful/forced shutdown.
- [x] Unit tests for supervisor startup, readiness timeout, early exit, loopback restriction, and duplicate names.
- [x] Connect the supervisor to a llama.cpp runtime with generation/embedding processes and backend start/stop commands.
- [x] Pin candidate Windows x64 CUDA/CPU runtime archives and model artifacts with SHA-256 hashes in `runtime/lock.json`.
- [x] Add a build-time acquisition script that verifies SHA-256 before safe extraction and stages CUDA and CPU runtime folders.
- [x] Install the pinned b13101 Windows CUDA and CPU runtime archives; Windows execution and CUDA device enumeration have been confirmed on the development machine.
- [x] Add a resumable model acquisition command that cross-checks the lock file against the application manifest, verifies SHA-256, and atomically installs models under per-user application data.
- [ ] Complete clean-machine packaging validation and validate CPU fallback inference.
- [ ] Verify real local generation and 384-dimensional embedding round trips.

The process supervisor is deliberately independent of llama.cpp. The llama.cpp runtime resolves its executable from the application resource layout and model artifacts from the installed manifest and per-user data directory. Paths and endpoints are never accepted from renderer-supplied executable paths.

## Pinned candidate models — not yet production-approved

### Generation

Candidate: `ggml-org/Qwen3.5-4B-GGUF`, Q4_K_M.

- The model repository identifies the license as Apache-2.0.
- The official GGUF repository documents direct use with llama.cpp.
- The reported Q4_K_M artifact is approximately 3.03 GB.
- This is a candidate for evaluation, not a final quality or performance commitment.

Source: https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF

### Embeddings

Candidate: `BAAI/bge-small-en-v1.5`, F16 GGUF conversion.

- The source BAAI model is MIT-licensed.
- A llama.cpp-compatible GGUF conversion is available from CompendiumLabs.
- The F16 artifact is approximately 65 MB and produces 384-dimensional embeddings.
- The conversion's provenance and retrieval behavior must be validated before shipping it.

Sources:
- https://huggingface.co/BAAI/bge-small-en-v1.5
- https://huggingface.co/CompendiumLabs/bge-small-en-v1.5-gguf

## Hardware and fallback strategy

- Prefer CUDA acceleration when a compatible NVIDIA runtime is present.
- Keep a CPU-capable path available; a machine without CUDA must not be blocked from using the app.
- Detect actual backend initialization from runtime output/health, not from GPU model names or the presence of a driver alone.
- Start with a conservative context size and configurable GPU layer offload. Do not assume a model's advertised maximum context is practical on every machine.
- The developer test machine has an RTX 4080 with 16 GB VRAM, but release defaults must be tested on lower-memory systems too.

The llama.cpp build documentation describes CUDA builds and notes that the CPU backend is built by default. Official Windows release assets include x64 CPU and CUDA variants.

Sources:
- https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md
- https://github.com/ggml-org/llama.cpp/releases

## Security and offline requirements

- Inference processes are local child processes, not external services.
- Use loopback-only networking and an application-selected available port.
- No API key is required on the local server; therefore the server must never be exposed to the LAN.
- Model acquisition is a first-run/setup operation with pinned artifact URLs, expected file sizes, SHA-256 checksums, and license notices.
- Once setup completes, inference and document processing must work without internet access.
- Never silently download or update model/runtime binaries during normal app use.

## M2 implementation sequence

1. Add a runtime manifest with exact runtime version, platform, architecture, artifact URL, checksum, and license notice.
2. Add a backend process supervisor and health/readiness protocol, initially tested with a stub executable. **Implemented.**
3. Integrate the chat and embedding model processes and backend lifecycle commands. **Implemented; actual binaries and models are still required for runtime validation.**
4. Download and verify pinned Windows CUDA/CPU archives, safely extract them, and stage both runtime folders. **Implemented and executed successfully on Windows; CUDA device enumeration is confirmed.**
5. Download the pinned generation and embedding GGUF artifacts into per-user data storage, resume interrupted transfers, verify SHA-256, and atomically install. **Downloader and automated tests implemented; actual model download remains to be run on Windows.**
6. Validate real local prompt/response and embedding round trips, including CPU fallback.
7. Add a small regression corpus for grounded answer behavior before connecting generation to document retrieval.
8. Package runtime binaries and model artifacts only after checksums, licensing, clean-machine installation, and offline operation are verified.

## Acceptance criteria

- The app starts and reports a clear engine state: unavailable, starting, ready, or failed.
- A local prompt returns a response without network access.
- Embedding input returns a finite 384-dimensional vector for the selected BGE model.
- CUDA is used when supported and selected; CPU fallback works when CUDA is unavailable.
- All inference listeners are bound to loopback only.
- The packaged app can start the runtime from its installed resource directory.
- No runtime or model downloads occur after setup has completed.
- Tests cover process startup failure, readiness timeout, malformed responses, unexpected process exit, and shutdown.
