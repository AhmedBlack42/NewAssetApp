from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from .config import StudioConfig
from .importer import BundleImportError
from .store import StudioStore


_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_path(root: Path, relative: str) -> Path:
    posix = PurePosixPath(str(relative).replace("\\", "/"))
    if posix.is_absolute() or any(part in {"", ".", ".."} for part in posix.parts):
        raise BundleImportError(f"Unsafe canonical dataset path: {relative}")
    path = root.joinpath(*posix.parts).resolve()
    if root.resolve() not in path.parents:
        raise BundleImportError(f"Canonical dataset path escapes its root: {relative}")
    return path


class CanonicalSourceService:
    """Validates immutable NewAssetApp canonical source versions for Studio import."""

    def __init__(self, config: StudioConfig, store: StudioStore):
        self.config = config
        self.store = store

    def scan(self, source_root: Path | str | None = None) -> list[dict]:
        root = Path(source_root or self.config.training_source_dir).resolve()
        if not root.is_dir():
            return []
        candidates = []
        for manifest_path in root.rglob("dataset_manifest.json"):
            if any(part in {"imports", ".git", "__pycache__"} for part in manifest_path.relative_to(root).parts):
                continue
            if manifest_path.is_symlink():
                raise BundleImportError(f"Canonical dataset manifest must not be a symbolic link: {manifest_path}")
            candidates.append(manifest_path.parent)
        datasets = []
        for path in sorted(set(candidates)):
            dataset = self.inspect(path)
            if dataset["status"] == "active":
                datasets.append(dataset)
        return datasets

    def inspect(self, dataset_dir: Path | str) -> dict:
        root = Path(dataset_dir).resolve()
        manifest_path = root / "dataset_manifest.json"
        hashes_path = root / "hashes.json"
        if not manifest_path.is_file() or not hashes_path.is_file():
            raise BundleImportError(f"Canonical dataset manifests are missing: {root}")
        if manifest_path.is_symlink() or hashes_path.is_symlink():
            raise BundleImportError(f"Canonical dataset manifests must not be symbolic links: {root}")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            hashes = json.loads(hashes_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise BundleImportError(f"Canonical dataset metadata is invalid: {root}") from error
        if (manifest.get("schema_version") != 1
                or manifest.get("format") != "newassetapp.canonical-training-source"):
            raise BundleImportError(f"Unsupported canonical dataset manifest: {root}")
        dataset_id, version, kind = (manifest.get("dataset_id"), manifest.get("version"),
                                     manifest.get("kind"))
        status = manifest.get("status", "active")
        if (not isinstance(dataset_id, str) or not _SAFE_ID.fullmatch(dataset_id)
                or not isinstance(version, str) or not _SAFE_ID.fullmatch(version)
                or kind not in {"cnn_head", "independent_cnn_model", "yolo_detector"}
                or status not in {"active", "superseded"}):
            raise BundleImportError(f"Canonical dataset identity is invalid: {root}")
        files = manifest.get("files")
        if not isinstance(files, dict) or hashes.get("files") != files:
            raise BundleImportError(f"Canonical dataset file catalogs differ: {root}")
        if _sha256_file(hashes_path).casefold() != str(manifest.get("hashes_sha256", "")).casefold():
            raise BundleImportError(f"Canonical hashes.json SHA256 mismatch: {root}")
        expected = set(files) | {"hashes.json", "dataset_manifest.json"}
        actual = set()
        for path in root.rglob("*"):
            if path.is_symlink():
                raise BundleImportError(f"Canonical dataset contains a symbolic link: {path}")
            if path.is_file():
                actual.add(path.relative_to(root).as_posix())
        if actual != expected:
            missing = sorted(expected - actual)
            extra = sorted(actual - expected)
            raise BundleImportError(
                f"Canonical dataset file inventory mismatch; missing={missing[:5]}, extra={extra[:5]}."
            )
        for relative, identity in files.items():
            path = _safe_path(root, relative)
            if (not path.is_file()
                    or path.stat().st_size != int(identity.get("bytes", -1))
                    or _sha256_file(path).casefold() != str(identity.get("sha256", "")).casefold()):
                raise BundleImportError(f"Canonical dataset payload hash mismatch: {relative}")
        manifest_sha256 = _sha256_file(manifest_path)
        inventory = manifest.get("inventory") or {}
        return {
            "dataset_id": dataset_id,
            "version": version,
            "status": status,
            "kind": kind,
            "path": str(root),
            "manifest_sha256": manifest_sha256,
            "manifest": manifest,
            "model_id": (manifest.get("model") or {}).get("id"),
            "head_id": (manifest.get("model") or {}).get("head_id"),
            "registry_id": (manifest.get("target_identity") or {}).get("registry_id"),
            "registry_version": (manifest.get("target_identity") or {}).get("registry_version"),
            "sample_count": int(inventory.get("sample_count", 0)),
            "eligible_count": int(inventory.get("eligible_count", 0)),
            "pending_count": int(inventory.get("pending_count", 0)),
            "unresolved_count": int(inventory.get("unresolved_count", 0)),
            "missing_count": int(inventory.get("missing_count", 0)),
            "training_ready": bool(manifest.get("training_ready")),
        }

    def import_dataset(self, dataset_dir: Path | str) -> dict:
        source = self.inspect(dataset_dir)
        if source["status"] != "active":
            raise BundleImportError("Superseded canonical dataset versions cannot be imported.")
        manifest = source["manifest"]
        dataset_id, version = source["dataset_id"], source["version"]
        kind = source["kind"]
        target_parent = (self.config.storage_dir / "canonical_datasets" /
                         kind / dataset_id).resolve()
        storage_root = self.config.storage_dir.resolve()
        if target_parent != storage_root and storage_root not in target_parent.parents:
            raise BundleImportError("Canonical Studio storage path escaped Studio-owned storage.")
        final = target_parent / version
        self.config.ensure_directories()
        with self.store.connect() as db:
            existing = db.execute(
                """SELECT canonical_sha256,studio_path FROM canonical_dataset_imports
                   WHERE dataset_id=? AND version=?""", (dataset_id, version)
            ).fetchone()
        if existing:
            if existing["canonical_sha256"] != source["manifest_sha256"]:
                raise BundleImportError("A different canonical manifest already owns this dataset version.")
            if not Path(existing["studio_path"]).is_dir():
                raise BundleImportError("Imported canonical dataset is missing from Studio-owned storage.")
            copied = self.inspect(existing["studio_path"])
            if copied["manifest_sha256"] != source["manifest_sha256"]:
                raise BundleImportError("Studio-owned canonical dataset changed after import.")
            return {**source, "duplicate": True, "studio_path": existing["studio_path"]}
        if final.exists():
            copied = self.inspect(final)
            if copied["manifest_sha256"] != source["manifest_sha256"]:
                raise BundleImportError(f"Refusing to overwrite Studio canonical data: {final}")
            destination = final
            created_final = False
        else:
            target_parent.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".canonical_import_", dir=target_parent))
            shutil.rmtree(staging)
            try:
                shutil.copytree(source["path"], staging, symlinks=False)
                copied = self.inspect(staging)
                if copied["manifest_sha256"] != source["manifest_sha256"]:
                    raise BundleImportError("Studio copy failed canonical manifest verification.")
                os.replace(staging, final)
                destination = final
                created_final = True
            except Exception:
                if staging.exists():
                    shutil.rmtree(staging)
                raise
        try:
            with self.store.connect() as db:
                db.execute(
                    """INSERT INTO canonical_dataset_imports(
                         dataset_id,version,kind,canonical_sha256,source_path,studio_path,manifest_json)
                       VALUES(?,?,?,?,?,?,?)""",
                    (dataset_id, version, kind, source["manifest_sha256"], source["path"],
                     str(destination), json.dumps(manifest, ensure_ascii=False, sort_keys=True)),
                )
        except Exception:
            if created_final:
                shutil.rmtree(destination)
            raise
        return {**source, "duplicate": False, "studio_path": str(destination)}
