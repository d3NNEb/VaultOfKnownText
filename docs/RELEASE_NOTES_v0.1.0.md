# VaultOfKnownText v0.1.0 — Initial Release

VaultOfKnownText is a Windows desktop application for building a private, local document library and asking questions grounded in its contents.

## Highlights

- **Local document library:** Import PDF, EPUB, DOCX, RTF, TXT, Markdown, and HTML files.
- **Hybrid retrieval:** Combine SQLite FTS5 keyword search with semantic vector retrieval.
- **Grounded Q&A:** Ask questions about indexed documents and inspect source references and excerpts.
- **Conversation continuity:** Reopen previous conversations and ask follow-up questions.
- **Watched folders:** Detect added, changed, and removed files and process eligible documents automatically.
- **Automatic embeddings:** Newly indexed documents are embedded automatically when the local inference engine is ready.
- **Local inference:** Uses llama.cpp with separate generation and embedding servers. No cloud AI account or API key is required.
- **Private runtime:** The packaged app includes its own Python runtime and backend dependencies.

## Installation

This release is distributed as a Windows x64 NSIS Web installer pair. Download both files and keep them in the same folder:

1. `VaultOfKnownText-Setup-0.1.0.exe`
2. `vaultofknowntext-0.1.0-x64.nsis.7z`

Run the setup executable with its matching companion archive beside it.

**The first application launch requires an internet connection.** VaultOfKnownText downloads the pinned llama.cpp CUDA runtime, CUDA support libraries, CPU fallback runtime, generation model, and embedding model. Each artifact is checked against its pinned SHA-256 digest. Interrupted downloads can be retried; supported partial downloads are resumed.

After first-run setup completes, document extraction, indexing, embeddings, retrieval, and answer generation run locally. Normal application use does not require an internet connection.

## Existing user data

Application data is stored under:

`%LOCALAPPDATA%\\VaultOfKnownText`

Do not delete this directory when upgrading if you want to preserve local libraries, indexed documents, conversations, downloaded models, and runtime files. Original source documents remain in their original locations; removing an indexed document or deleting a library does not delete those source files.

## Requirements and limitations

- Windows 10/11, x64.
- Internet access for first-launch setup.
- Scanned/image-only PDFs require OCR; OCR is not included.
- The current embedding model is English-focused.
- Citation validation checks that source identifiers exist; it is not a formal semantic-entailment guarantee. Inspect source excerpts for important decisions.
- CUDA has been exercised on the developer's NVIDIA system. A separate CPU-only hardware validation is still outstanding; CPU fallback is included, but compatibility and performance should not be represented as broadly validated yet.

## Third-party components

The application is MIT-licensed. The pinned generation model is Apache-2.0, and the embedding model is MIT-licensed. llama.cpp and the private Python runtime are third-party components; consult their upstream licenses and notices. Pinned artifact identities and SHA-256 values are recorded in `runtime/lock.json` and `models/manifest.json`.
