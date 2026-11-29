from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath


COLAB_RAR_MIN_BYTES = 500_000_000
RAR_SIGNATURES = (b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00")


def find_rar_writer() -> str | None:
    for name in ("rar", "winrar"):
        found = shutil.which(name)
        if found:
            return found
    candidates = (
        Path(os.environ.get("ProgramFiles", "")) / "WinRAR" / "WinRAR.exe",
        Path(os.environ.get("ProgramFiles", "")) / "WinRAR" / "Rar.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "WinRAR" / "WinRAR.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "WinRAR" / "Rar.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def package_uncompressed_size(package_dir: Path) -> int:
    package_dir = Path(package_dir)
    return sum(path.stat().st_size for path in package_dir.rglob("*") if path.is_file())


def _archive_size_meets_minimum(size_bytes: int) -> bool:
    return size_bytes >= COLAB_RAR_MIN_BYTES


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative_manifest_path(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError("Package manifest contains an invalid relative file path.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("Package manifest contains an unsafe relative file path.")
    if path.as_posix() != value:
        raise ValueError("Package manifest file paths must use canonical POSIX separators.")
    return path.as_posix()


def _checked_file_map(value: object) -> dict[str, dict]:
    if not isinstance(value, dict):
        raise ValueError("Package manifest files must be a mapping.")
    result = {}
    for raw_path, raw_metadata in value.items():
        relative = _relative_manifest_path(raw_path)
        if not isinstance(raw_metadata, dict):
            raise ValueError(f"Package manifest metadata is invalid for {relative}.")
        digest = raw_metadata.get("sha256")
        size = raw_metadata.get("bytes")
        if (not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in digest)
                or isinstance(size, bool) or not isinstance(size, int) or size < 0):
            raise ValueError(f"Package manifest hash or byte count is invalid for {relative}.")
        result[relative] = {"sha256": digest.casefold(), "bytes": size}
    return result


def _package_manifest_files(package_dir: Path) -> tuple[dict, dict[str, dict]]:
    package_dir = Path(package_dir)
    manifest_path = package_dir / "package_manifest.json"
    if not package_dir.is_dir() or not manifest_path.is_file():
        raise ValueError("A staged package directory with package_manifest.json is required.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Package manifest must contain a JSON object.")
    expected = _checked_file_map(manifest.get("files"))
    if not expected:
        raise ValueError("Package manifest does not list any package files.")

    actual_paths = set()
    for path in package_dir.rglob("*"):
        if path.is_symlink():
            raise ValueError("Package contains a symbolic link; archive creation is blocked.")
        if path.is_file():
            relative = path.relative_to(package_dir).as_posix()
            if relative != "package_manifest.json":
                actual_paths.add(relative)
    if actual_paths != set(expected):
        raise ValueError("Package files do not exactly match package_manifest.json.")
    for relative, metadata in expected.items():
        path = package_dir.joinpath(*PurePosixPath(relative).parts)
        if path.stat().st_size != metadata["bytes"] or _sha256(path) != metadata["sha256"]:
            raise ValueError(f"Package file failed its size or SHA-256 check: {relative}.")

    hash_manifest_path = package_dir / "hash_manifest.json"
    if hash_manifest_path.is_file():
        hash_manifest = json.loads(hash_manifest_path.read_text(encoding="utf-8"))
        if not isinstance(hash_manifest, dict):
            raise ValueError("hash_manifest.json must contain a JSON object.")
        hash_files = _checked_file_map(hash_manifest.get("files"))
        for relative, metadata in hash_files.items():
            if expected.get(relative) != metadata:
                raise ValueError(f"hash_manifest.json disagrees with package_manifest.json: {relative}.")
    return manifest, expected


def _failure(reason: str, *, status: str = "failed", **details) -> dict:
    return {"status": status, "reason": reason, **details}


def inspect_colab_rar_readiness(package_dir: Path) -> dict:
    package_dir = Path(package_dir)
    uncompressed = package_uncompressed_size(package_dir) if package_dir.is_dir() else 0
    writer = find_rar_writer()
    manifest_error = None
    try:
        _package_manifest_files(package_dir)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        manifest_error = str(error)
    ready_to_attempt = writer is not None and manifest_error is None
    return {
        "status": "ready_to_attempt" if ready_to_attempt else "blocked",
        "minimum_rar_bytes": COLAB_RAR_MIN_BYTES,
        "uncompressed_package_bytes": uncompressed,
        "rar_writer": writer,
        "rar_available": writer is not None,
        "package_manifest_valid": manifest_error is None,
        "package_manifest_error": manifest_error,
        "archive_size_verified": False,
        "reason": (None if ready_to_attempt else
                   "A legitimate RAR writer is unavailable." if writer is None else manifest_error),
    }


def validate_colab_rar(package_dir: Path, archive_path: Path, *, writer: str | None = None) -> dict:
    package_dir = Path(package_dir).resolve()
    archive_path = Path(archive_path).resolve()
    writer = writer or find_rar_writer()
    if writer is None:
        return _failure(
            "No legitimate RAR writer is available; install or configure the existing WinRAR/RAR executable.",
            status="blocked", archive=str(archive_path), rar_available=False,
        )
    if archive_path.suffix.casefold() != ".rar":
        return _failure("The archive path must use the .rar extension.", archive=str(archive_path))
    if not archive_path.is_file():
        return _failure("No real .rar archive exists at the requested path.", status="blocked",
                        archive=str(archive_path), rar_available=True)
    archive_size = archive_path.stat().st_size
    common = {"archive": str(archive_path), "archive_size": archive_size,
              "minimum_rar_bytes": COLAB_RAR_MIN_BYTES, "rar_writer": writer}
    if not _archive_size_meets_minimum(archive_size):
        return _failure(
            f"The actual RAR archive is {archive_size:,} bytes; the exact minimum is "
            f"{COLAB_RAR_MIN_BYTES:,} bytes.",
            status="blocked", remaining_bytes=COLAB_RAR_MIN_BYTES - archive_size, **common,
        )
    try:
        manifest, expected_files = _package_manifest_files(package_dir)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as error:
        return _failure(f"Staged package validation failed: {error}", **common)
    with archive_path.open("rb") as stream:
        signature = stream.read(8)
    if not any(signature.startswith(value) for value in RAR_SIGNATURES):
        return _failure("The archive does not have a recognized RAR4 or RAR5 signature.", **common)

    try:
        integrity = subprocess.run(
            [writer, "t", str(archive_path)], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, timeout=3600,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return _failure(f"RAR integrity test could not run: {error}", **common)
    if integrity.returncode != 0:
        return _failure(
            integrity.stdout.strip() or "RAR integrity test failed.",
            integrity_test="failed", **common,
        )

    try:
        with tempfile.TemporaryDirectory(prefix="studio_rar_verify_") as temporary:
            extracted = Path(temporary)
            extraction = subprocess.run(
                [writer, "x", "-o+", str(archive_path), str(extracted) + os.sep],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=3600,
            )
            if extraction.returncode != 0:
                return _failure(
                    extraction.stdout.strip() or "RAR contents could not be extracted for validation.",
                    integrity_test="passed", contents_test="failed", **common,
                )
            extracted_manifest, extracted_files = _package_manifest_files(extracted)
            if extracted_files != expected_files or extracted_manifest != manifest:
                return _failure(
                    "RAR contents or package manifest differ from the staged package.",
                    integrity_test="passed", contents_test="failed", **common,
                )
    except (OSError, TypeError, ValueError, json.JSONDecodeError,
            subprocess.SubprocessError) as error:
        return _failure(
            f"RAR contents or package hashes failed validation: {error}",
            integrity_test="passed", contents_test="failed", **common,
        )
    return {
        "status": "ready",
        **common,
        "archive_format": "RAR",
        "integrity_test": "passed",
        "contents_test": "passed",
        "manifest_and_hashes_verified": True,
        "package_type": manifest.get("package_type"),
    }


def create_colab_rar(package_dir: Path, output_archive: Path) -> dict:
    package_dir = Path(package_dir).resolve()
    output_archive = Path(output_archive).resolve()
    readiness = inspect_colab_rar_readiness(package_dir)
    if not readiness["rar_available"]:
        return _failure(
            "No legitimate RAR writer is available. Use the existing WinRAR/RAR executable; "
            "no ZIP fallback will be generated.",
            status="blocked", minimum_rar_bytes=COLAB_RAR_MIN_BYTES,
            rar_available=False, archive=None,
        )
    if not readiness["package_manifest_valid"]:
        return _failure(
            f"Staged package validation failed: {readiness['package_manifest_error']}",
            minimum_rar_bytes=COLAB_RAR_MIN_BYTES,
            package_manifest_valid=False, archive=None,
        )
    if output_archive.suffix.casefold() != ".rar":
        return _failure("The output archive path must use the .rar extension.", archive=str(output_archive))
    try:
        output_archive.relative_to(package_dir)
    except ValueError:
        pass
    else:
        return _failure("The RAR archive must be outside the staged package directory.",
                        archive=str(output_archive))
    if output_archive.exists():
        return _failure("Output archive already exists; archive creation never overwrites it.",
                        archive=str(output_archive))
    output_archive.parent.mkdir(parents=True, exist_ok=True)
    writer = readiness["rar_writer"]
    command = [writer, "a", "-ep1", "-r", "-m5", str(output_archive),
               str(package_dir) + os.sep + "*"]
    try:
        completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, timeout=3600)
    except (OSError, subprocess.SubprocessError) as error:
        return _failure(f"RAR creation could not run: {error}", archive=str(output_archive))
    if completed.returncode != 0 or not output_archive.is_file():
        return _failure(completed.stdout.strip() or "RAR writer did not create an archive.",
                        archive=str(output_archive), returncode=completed.returncode)
    return validate_colab_rar(package_dir, output_archive, writer=writer)
