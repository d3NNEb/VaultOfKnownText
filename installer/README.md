# Windows installer

The project uses electron-builder with an NSIS target. The current configuration is a starting point only; it is not yet a self-contained offline installer.

Before declaring a release ready, package and verify:
- A private, pinned Python runtime
- A compatible llama.cpp build (CPU and supported NVIDIA CUDA path)
- The selected embedding and GGUF generation model artifacts
- OCR binaries and trained data if OCR is enabled

Run a clean-machine installation and then test with networking disabled. Confirm that no runtime download or external connection is attempted.
