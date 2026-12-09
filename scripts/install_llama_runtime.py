"""Download, verify, and stage pinned llama.cpp Windows runtime archives.

This is a build-time tool. It never runs as part of normal application startup.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import ssl
import tempfile
from urllib.error import URLError
from urllib.request import Request, urlopen
import zipfile


MAX_ARCHIVE_ENTRIES = 100_000
MAX_UNCOMPRESSED_BYTES = 8 * 1024 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
CUDA_DLL_PATTERN = re.compile(r"^(?:cudart64_|cublas64_|cublasLt64_)[^/\\]+\.dll$", re.IGNORECASE)


class RuntimeInstallError(RuntimeError):
    """Raised when a pinned runtime cannot be safely installed."""


def build_download_ssl_context() -> ssl.SSLContext:
    """Use Windows' trusted root store in addition to Python's default roots."""
    context = ssl.create_default_context()
    if os.name != "nt":
        return context

    enum_certificates = getattr(ssl, "enum_certificates", None)
    der_to_pem = getattr(ssl, "DER_cert_to_PEM_cert", None)
    if enum_certificates is None or der_to_pem is None:
        return context

    roots: list[str] = []
    try:
        for certificate, encoding, trust in enum_certificates("ROOT"):
            if encoding == "x509_asn" and (
                trust is True
                or (isinstance(trust, set) and "1.3.6.1.5.5.7.3.1" in trust)
            ):
                roots.append(der_to_pem(certificate))
    except OSError:
        # Keep the standard verified Python trust configuration if Windows
        # does not allow reading its root store.
        return context

    if roots:
        context.load_verify_locations(cadata="".join(roots))
    return context


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_verified(asset: dict[str, str], cache_dir: Path) -> Path:
    asset_id = asset.get("id", "")
    url = asset.get("url", "")
    expected = asset.get("sha256", "").lower()
    if not asset_id or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise RuntimeInstallError("Runtime lock entry is missing a valid id or SHA-256.")
    if not url.startswith("https://"):
        raise RuntimeInstallError(f"Refusing non-HTTPS runtime URL for {asset_id}.")

    cache_dir.mkdir(parents=True, exist_ok=True)
    archive = cache_dir / f"{asset_id}.zip"
    if archive.is_file() and sha256_file(archive) == expected:
        print(f"Using verified cache: {archive.name}")
        return archive
    archive.unlink(missing_ok=True)

    temporary = archive.with_suffix(".zip.part")
    temporary.unlink(missing_ok=True)
    digest = hashlib.sha256()
    request = Request(url, headers={"User-Agent": "VaultOfKnownText-runtime-installer/1.0"})
    try:
        with urlopen(request, timeout=60, context=build_download_ssl_context()) as response, temporary.open("wb") as output:
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
    except (OSError, URLError) as exc:
        temporary.unlink(missing_ok=True)
        raise RuntimeInstallError(f"Download failed for {asset_id}: {exc}") from exc

    actual = digest.hexdigest()
    if actual != expected:
        temporary.unlink(missing_ok=True)
        raise RuntimeInstallError(
            f"SHA-256 mismatch for {asset_id}: expected {expected}, received {actual}."
        )
    temporary.replace(archive)
    print(f"Downloaded and verified: {archive.name}")
    return archive


def safe_extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    total_size = 0
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) > MAX_ARCHIVE_ENTRIES:
            raise RuntimeInstallError(f"Archive has too many entries: {archive.name}")
        for entry in entries:
            raw_name = entry.filename.replace("\\", "/")
            relative = PurePosixPath(raw_name)
            mode = (entry.external_attr >> 16) & 0xFFFF
            if (
                not raw_name
                or relative.is_absolute()
                or any(
                    part in {"", ".", ".."}
                    or ":" in part
                    or part.endswith((" ", "."))
                    or re.match(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", part, re.IGNORECASE)
                    for part in relative.parts
                )
                or (mode and (mode & 0o170000) == 0o120000)
            ):
                raise RuntimeInstallError(f"Unsafe ZIP entry in {archive.name}: {entry.filename!r}")
            normalized = relative.as_posix().casefold()
            if normalized in seen:
                raise RuntimeInstallError(f"Duplicate ZIP entry in {archive.name}: {entry.filename!r}")
            seen.add(normalized)
            if entry.flag_bits & 0x1:
                raise RuntimeInstallError(f"Encrypted ZIP entry is not supported: {entry.filename}")
            total_size += entry.file_size
            if total_size > MAX_UNCOMPRESSED_BYTES:
                raise RuntimeInstallError(f"Archive expands beyond the safety limit: {archive.name}")

            target = destination.joinpath(*relative.parts)
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(entry, "r") as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, length=CHUNK_SIZE)


def find_server_directory(extracted: Path) -> Path:
    matches = [path for path in extracted.rglob("llama-server.exe") if path.is_file()]
    if len(matches) != 1:
        raise RuntimeInstallError(
            f"Expected exactly one llama-server.exe in archive; found {len(matches)}."
        )
    return matches[0].parent


def verify_matching_server_binaries(cpu_archive: Path, cuda_archive: Path) -> None:
    cpu_server = find_server_directory(cpu_archive) / "llama-server.exe"
    cuda_server = find_server_directory(cuda_archive) / "llama-server.exe"
    if sha256_file(cpu_server) != sha256_file(cuda_server):
        raise RuntimeInstallError(
            "The CUDA and CPU release archives contain different llama-server.exe builds."
        )


def stage_backend(extracted: Path, destination: Path) -> Path:
    source_dir = find_server_directory(extracted)
    destination.mkdir(parents=True, exist_ok=True)
    for item in source_dir.iterdir():
        target = destination / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
    executable = destination / "llama-server.exe"
    if not executable.is_file():
        raise RuntimeInstallError("llama-server.exe was not staged at the expected backend path.")
    return executable


def overlay_cuda_backend(extracted: Path, destination: Path) -> Path:
    matches = [path for path in extracted.rglob("ggml-cuda.dll") if path.is_file()]
    if len(matches) != 1:
        raise RuntimeInstallError(
            f"Expected exactly one ggml-cuda.dll in CUDA backend archive; found {len(matches)}."
        )
    target = destination / "ggml-cuda.dll"
    if target.exists():
        raise RuntimeInstallError("CPU base archive unexpectedly already contains ggml-cuda.dll.")
    shutil.copy2(matches[0], target)
    return target


def overlay_cuda_dlls(extracted: Path, destination: Path) -> int:
    matches = [path for path in extracted.rglob("*.dll") if CUDA_DLL_PATTERN.fullmatch(path.name)]
    if not matches:
        raise RuntimeInstallError("CUDA runtime archive contained none of the expected CUDA runtime DLLs.")
    names: set[str] = set()
    for source in matches:
        folded = source.name.casefold()
        if folded in names:
            raise RuntimeInstallError(f"Duplicate CUDA runtime DLL in archive: {source.name}")
        names.add(folded)
        shutil.copy2(source, destination / source.name)
    return len(matches)


def install(lock_path: Path, output_dir: Path, cache_dir: Path) -> None:
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        assets = {item["id"]: item for item in lock["llamaCpp"]["assets"]}
        cuda_asset = assets["windows-x64-cuda-12.4"]
        cuda_dll_asset = assets["windows-x64-cuda-12.4-runtime-dlls"]
        cpu_asset = assets["windows-x64-cpu-fallback"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeInstallError(f"Could not read required pinned assets from {lock_path}: {exc}") from exc

    downloads = {
        key: download_verified(asset, cache_dir)
        for key, asset in (
            ("cuda", cuda_asset),
            ("cuda_dlls", cuda_dll_asset),
            ("cpu", cpu_asset),
        )
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="vokt-runtime-") as temporary:
        work = Path(temporary)
        cuda_extract = work / "cuda"
        cuda_dll_extract = work / "cuda-dlls"
        cpu_extract = work / "cpu"
        safe_extract(downloads["cuda"], cuda_extract)
        safe_extract(downloads["cuda_dlls"], cuda_dll_extract)
        safe_extract(downloads["cpu"], cpu_extract)
        verify_matching_server_binaries(cpu_extract, cuda_extract)

        staged_cuda = work / "staged-cuda"
        staged_cpu = work / "staged-cpu"
        stage_backend(cpu_extract, staged_cpu)
        shutil.copytree(staged_cpu, staged_cuda)
        overlay_cuda_backend(cuda_extract, staged_cuda)
        dll_count = overlay_cuda_dlls(cuda_dll_extract, staged_cuda)

        for name, staged in (("cuda", staged_cuda), ("cpu", staged_cpu)):
            final = output_dir / name
            replacement = output_dir / f".{name}.new"
            backup = output_dir / f".{name}.old"
            shutil.rmtree(replacement, ignore_errors=True)
            shutil.copytree(staged, replacement)
            shutil.rmtree(backup, ignore_errors=True)
            if final.exists():
                final.replace(backup)
            replacement.replace(final)
            shutil.rmtree(backup, ignore_errors=True)

    print(f"Runtime staged successfully under: {output_dir}")
    print(f"CUDA runtime DLLs copied beside llama-server.exe: {dll_count}")
    print("Next: run llama-server.exe --version and --list-devices from each backend folder.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=Path("runtime/lock.json"))
    parser.add_argument("--output", type=Path, default=Path("runtime"))
    parser.add_argument("--cache", type=Path, default=Path(".cache/llama-runtime"))
    args = parser.parse_args()
    try:
        install(args.lock.resolve(), args.output.resolve(), args.cache.resolve())
    except (RuntimeInstallError, zipfile.BadZipFile, OSError) as exc:
        parser.exit(1, f"ERROR: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
