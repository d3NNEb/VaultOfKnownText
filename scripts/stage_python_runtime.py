"""Stage a pinned, private Python runtime for the packaged Windows application.

Run with a Windows x64 Python 3.14.x host interpreter:
    py -3.14 scripts/stage_python_runtime.py

The staged runtime is build output under runtime/python/ and is git-ignored.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
from urllib.request import Request, urlopen
import zipfile


ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "runtime" / "python-lock.json"
REQUIREMENTS = ROOT / "backend" / "requirements.txt"
CACHE_DIR = ROOT / ".cache" / "python-runtime"
STAGE_DIR = ROOT / "runtime" / "python"
BOOTSTRAP_DIR = ROOT / "release" / "bootstrap"
BOOTSTRAP_ARCHIVE = BOOTSTRAP_DIR / "vokt-python-runtime-3.14.11-win-x64.zip"
CHUNK_SIZE = 1024 * 1024
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024


class PythonRuntimeError(RuntimeError):
    """Raised when the pinned private Python runtime cannot be staged."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_lock(path: Path = LOCK_PATH) -> dict:
    try:
        lock = json.loads(path.read_text(encoding="utf-8"))
        item = lock["python"]
        version = item["version"]
        url = item["url"]
        expected = item["sha256"].lower()
        size = item["sizeBytes"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise PythonRuntimeError(f"Could not read Python runtime lock: {exc}") from exc

    if not isinstance(version, str) or not version or not url.startswith("https://"):
        raise PythonRuntimeError("Python runtime lock has invalid version or URL.")
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise PythonRuntimeError("Python runtime lock has an invalid SHA-256.")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0 or size > MAX_ARCHIVE_BYTES:
        raise PythonRuntimeError("Python runtime lock has an invalid archive size.")
    return item


def download_archive(item: dict, cache_dir: Path = CACHE_DIR) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    archive = cache_dir / f"python-{item['version']}-embeddable-amd64.zip"
    if archive.is_file():
        if archive.stat().st_size == item["sizeBytes"] and sha256_file(archive) == item["sha256"]:
            print(f"Using verified Python runtime cache: {archive.name}")
            return archive
        archive.unlink()

    temporary = archive.with_suffix(".zip.part")
    temporary.unlink(missing_ok=True)
    digest = hashlib.sha256()
    received = 0
    request = Request(item["url"], headers={"User-Agent": "VaultOfKnownText-python-runtime/1.0"})
    try:
        with urlopen(request, timeout=60) as response, temporary.open("wb") as output:
            final_url = response.geturl()
            if not final_url.lower().startswith("https://"):
                raise PythonRuntimeError("Refusing an insecure redirect for the Python runtime.")
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                received += len(chunk)
                if received > item["sizeBytes"]:
                    raise PythonRuntimeError("Python runtime download exceeded its pinned size.")
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    if received != item["sizeBytes"] or digest.hexdigest() != item["sha256"]:
        temporary.unlink(missing_ok=True)
        raise PythonRuntimeError(
            f"Python runtime verification failed (received {received} bytes; "
            f"expected {item['sizeBytes']} bytes and SHA-256 {item['sha256']})."
        )
    temporary.replace(archive)
    print(f"Downloaded and verified Python {item['version']}.")
    return archive


def safe_extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            raw_name = entry.filename.replace("\\", "/")
            relative = PurePosixPath(raw_name)
            if (
                not raw_name
                or relative.is_absolute()
                or any(part in {"", ".", ".."} or ":" in part for part in relative.parts)
            ):
                raise PythonRuntimeError(f"Unsafe Python ZIP entry: {entry.filename!r}")
            target = destination.joinpath(*relative.parts)
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(entry, "r") as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, length=CHUNK_SIZE)


def host_python_matches_runtime(host_version: tuple[int, ...], runtime_version: tuple[int, ...]) -> bool:
    """A host patch release can stage the separately pinned runtime of the same minor series."""
    return host_version[:2] == runtime_version[:2]


def stage(item: dict) -> None:
    expected_version = tuple(int(part) for part in item["version"].split("."))
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise PythonRuntimeError("The private application runtime must be staged on Windows x64.")
    if not host_python_matches_runtime(sys.version_info, expected_version):
        raise PythonRuntimeError(
            f"Run this script with Python {expected_version[0]}.{expected_version[1]}.x x64; "
            f"the current interpreter is {sys.version.split()[0]}."
        )
    if not REQUIREMENTS.is_file():
        raise PythonRuntimeError(f"Missing backend requirements file: {REQUIREMENTS}")

    archive = download_archive(item)
    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True)
    safe_extract(archive, STAGE_DIR)

    python_exe = STAGE_DIR / "python.exe"
    pth_files = list(STAGE_DIR.glob("python*._pth"))
    if not python_exe.is_file() or len(pth_files) != 1:
        raise PythonRuntimeError("The embeddable archive did not contain the expected Python executable and ._pth file.")

    site_packages = STAGE_DIR / "Lib" / "site-packages"
    site_packages.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable, "-m", "pip", "install",
            "--disable-pip-version-check",
            "--no-warn-script-location",
            "--no-compile",
            "--target", str(site_packages),
            "-r", str(REQUIREMENTS),
        ],
        cwd=ROOT,
        check=True,
    )

    # The executable lives at resources/runtime/python/python.exe.
    # ..\\.. resolves to resources/, where electron-builder places backend/.
    pth_files[0].write_text(
        "python314.zip\n.\nLib\nLib\\site-packages\n..\\..\nimport site\n",
        encoding="utf-8",
    )

    smoke_test = (
        "import sys; "
        "import backend.main; "
        "import pypdf, docx, fontTools, striprtf; "
        "print('Private Python runtime ready:', sys.version.split()[0]); "
        "print('Backend and extraction dependencies import successfully.')"
    )
    subprocess.run([str(python_exe), "-c", smoke_test], cwd=ROOT, check=True)
    print(f"Staged private Python runtime: {STAGE_DIR}")
    create_bootstrap_archive()


def create_bootstrap_archive() -> Path:
    """Create the separately downloadable, verified Python bootstrap package."""
    if not (STAGE_DIR / "python.exe").is_file():
        raise PythonRuntimeError("Cannot package the private Python runtime before staging it.")
    BOOTSTRAP_DIR.mkdir(parents=True, exist_ok=True)
    temporary = BOOTSTRAP_ARCHIVE.with_suffix(".zip.part")
    temporary.unlink(missing_ok=True)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for source in sorted(STAGE_DIR.rglob("*")):
                if source.is_file():
                    bundle.write(source, Path("python") / source.relative_to(STAGE_DIR))
        if not zipfile.is_zipfile(temporary):
            raise PythonRuntimeError("The generated Python bootstrap package is not a valid ZIP archive.")
        with zipfile.ZipFile(temporary) as bundle:
            names = set(bundle.namelist())
            if "python/python.exe" not in names or not any(name.startswith("python/Lib/site-packages/") for name in names):
                raise PythonRuntimeError("The Python bootstrap package is missing its interpreter or dependencies.")
        temporary.replace(BOOTSTRAP_ARCHIVE)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    digest = sha256_file(BOOTSTRAP_ARCHIVE)
    lock = {
        "schemaVersion": 1,
        "archive": BOOTSTRAP_ARCHIVE.name,
        "sizeBytes": BOOTSTRAP_ARCHIVE.stat().st_size,
        "sha256": digest,
        "pythonVersion": "3.14.11",
    }
    lock_path = BOOTSTRAP_DIR / "bootstrap-lock.json"
    lock_temporary = lock_path.with_suffix(".json.part")
    lock_temporary.write_text(json.dumps(lock, indent=2) + "\\n", encoding="utf-8")
    lock_temporary.replace(lock_path)
    print(f"Created first-run Python package: {BOOTSTRAP_ARCHIVE}")
    print(f"Package size: {BOOTSTRAP_ARCHIVE.stat().st_size:,} bytes")
    print(f"Package SHA-256: {digest}")
    return BOOTSTRAP_ARCHIVE


def main() -> int:
    try:
        stage(load_lock())
    except (PythonRuntimeError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f"Python runtime staging failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
