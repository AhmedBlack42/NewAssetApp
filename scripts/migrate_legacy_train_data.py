from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "train_data"
EXPORT_ROOT = PROJECT_ROOT / "training_source"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def main() -> int:
    if not SOURCE_ROOT.is_dir():
        raise SystemExit(f"Legacy source directory missing: {SOURCE_ROOT}")
    EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
    destination = EXPORT_ROOT / "imports" / "legacy_train_data" / utc_stamp()
    staging = destination.parent / ("." + destination.name + ".staging")
    staging.mkdir(parents=True, exist_ok=False)

    files = sorted(path for path in SOURCE_ROOT.rglob("*") if path.is_file())
    records = []
    copied = 0
    failed = []
    for source in files:
        relative = source.relative_to(SOURCE_ROOT).as_posix()
        target = staging / "payload" / Path(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        source_hash = sha256(source)
        try:
            shutil.copy2(source, target)
            target_hash = sha256(target)
            if target_hash.casefold() != source_hash.casefold():
                failed.append({"relative_path": relative, "reason": "post_copy_sha256_mismatch"})
                continue
            copied += 1
            records.append({
                "relative_path": relative,
                "bytes": target.stat().st_size,
                "sha256": target_hash,
            })
        except OSError as error:
            failed.append({"relative_path": relative, "reason": f"copy_error:{error}"})

    if failed:
        raise RuntimeError(
            f"COPY+VERIFY failed for {len(failed)} files; staging retained at {staging}"
        )

    manifest = {
        "schema_version": 1,
        "snapshot_id": destination.name,
        "source_root": str(SOURCE_ROOT.resolve()),
        "source_type": "legacy_train_data_copy",
        "copy_policy": "COPY+VERIFY",
        "source_modified": False,
        "source_file_count": len(files),
        "copied_file_count": copied,
        "failed_file_count": len(failed),
        "records": records,
        "audit_reports": [
            "PHASE4B_PRE_MIGRATION_INVENTORY.json",
            "PHASE4B_IMAGE_QUALITY.json",
            "PHASE5B_CLOTHING_DATASET_REAUDIT.json",
        ],
        "training_ready": False,
        "training_ready_reason": "Historical split metadata and unresolved labels require Studio validation.",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (staging / "audit_reports").mkdir(parents=True, exist_ok=True)
    for report_name in manifest["audit_reports"]:
        report = PROJECT_ROOT / "reports" / report_name
        if report.is_file():
            shutil.copy2(report, staging / "audit_reports" / report_name)
    (staging / "import_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    staging.rename(destination)
    print(json.dumps({
        "status": "completed",
        "destination": str(destination),
        "source_file_count": len(files),
        "copied_file_count": copied,
        "failed_file_count": len(failed),
        "python_executable": str(Path(sys.executable).resolve()),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
