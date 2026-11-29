from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, UnidentifiedImageError


ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "TrainingDatasetStudio" / "registries" / "yolo_detector_v1.json"
CHECKPOINT = ROOT / "models" / "yolo" / "best.pt"
SOURCE_ROOT = ROOT / "train_data" / "yolo"
WORKSPACE = ROOT / "TrainingDatasetStudio" / "annotation_workspaces" / "yolo_detector_v1_manual"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_registry() -> dict:
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    if (registry.get("registry_id") != "newassetapp_yolo_detector_v1"
            or registry.get("schema_version") != 1
            or registry.get("status") != "approved_target_registry"
            or not isinstance(registry.get("class_count"), int)):
        raise ValueError("Approved YOLO registry identity or status is invalid.")
    rows = registry["classes"]
    if len(rows) != registry["class_count"]:
        raise ValueError("Approved YOLO registry class count differs from its class rows.")
    classes: dict[int, str] = {}
    names: set[str] = set()
    for row in rows:
        class_id = row.get("id")
        name = row.get("name")
        if (isinstance(class_id, bool) or not isinstance(class_id, int)
                or not isinstance(name, str) or not name.strip()
                or class_id in classes or name in names):
            raise ValueError("Approved YOLO registry contains duplicate or malformed identities.")
        classes[class_id] = name
        names.add(name)
    if sorted(classes) != list(range(registry["class_count"])):
        raise ValueError("Approved YOLO registry IDs are not contiguous 0-based identities.")
    if registry["class_count"] != 31:
        raise ValueError("Approved YOLO registry is not the required 31 classes.")

    names_path = REGISTRY_PATH.parent / "classes.txt"
    checksum_path = REGISTRY_PATH.parent / str(registry["class_map_sha256_file"])
    listed = names_path.read_text(encoding="utf-8").splitlines()
    expected = [classes[index] for index in range(31)]
    if listed != expected:
        raise ValueError("Approved registry and classes.txt do not match.")
    if checksum_path.read_text(encoding="ascii").strip().split()[0].lower() != sha256_file(names_path):
        raise ValueError("Approved registry classes.txt checksum does not match.")
    return registry


def ordered_classes(registry: dict) -> list[str]:
    by_id = {int(row["id"]): str(row["name"]) for row in registry["classes"]}
    return [by_id[index] for index in range(registry["class_count"])]


def find_historical_label(image: Path) -> Path | None:
    labels = [path for path in SOURCE_ROOT.rglob("*")
              if path.is_file() and path.suffix.lower() == ".txt"
              and path.name != "classes.txt" and path.stem == image.stem]
    return labels[0] if len(labels) == 1 else None


def infer_source_group(image: Path) -> dict:
    return {
        "source_group": None,
        "source_group_identity": "unavailable",
        "verified_source_group": False,
    }


def validate_historical_label(path: Path | None) -> dict:
    if path is None:
        return {"available": False, "sha256": None, "status": "missing",
                "invalid_lines": [], "class_ids": [], "coordinate_failures": []}
    invalid_lines: list[str] = []
    coordinate_failures: list[str] = []
    class_ids: list[int] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        parts = line.split()
        if len(parts) != 5:
            invalid_lines.append(f"line {line_number}: expected 5 fields")
            continue
        try:
            class_id = int(parts[0])
            values = [float(value) for value in parts[1:]]
        except (TypeError, ValueError):
            invalid_lines.append(f"line {line_number}: non-numeric fields")
            continue
        class_ids.append(class_id)
        if class_id < 0 or class_id > 31:
            invalid_lines.append(f"line {line_number}: historical class ID {class_id} outside 0-31")
        if (any(value < 0.0 or value > 1.0 for value in values)
                or values[2] <= 0.0 or values[3] <= 0.0):
            coordinate_failures.append(f"line {line_number}: {line}")
    status = "invalid" if invalid_lines or coordinate_failures else "structurally_valid"
    return {
        "available": True,
        "sha256": sha256_file(path),
        "status": status,
        "invalid_lines": invalid_lines,
        "class_ids": class_ids,
        "coordinate_failures": coordinate_failures,
        "historical_only": True,
    }


def audit_historical_inventory(source_root: Path = SOURCE_ROOT) -> dict:
    image_paths = sorted(
        path for path in source_root.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )
    label_paths = sorted(
        path for path in source_root.rglob("*.txt")
        if path.is_file() and path.name.casefold() != "classes.txt"
        and (source_root / "labels") in path.parents
        or path.is_file() and path.suffix.lower() == ".txt"
        and path.name.casefold() != "classes.txt"
        and (source_root / "review_required" / "train" / "labels") in path.parents
    )
    by_stem_images: dict[str, list[Path]] = {}
    by_stem_labels: dict[str, list[Path]] = {}
    for path in image_paths:
        by_stem_images.setdefault(path.stem.casefold(), []).append(path)
    for path in label_paths:
        by_stem_labels.setdefault(path.stem.casefold(), []).append(path)

    matched_stems = set(by_stem_images) & set(by_stem_labels)
    missing_stems = set(by_stem_images) - set(by_stem_labels)
    orphan_stems = set(by_stem_labels) - set(by_stem_images)
    ambiguous_stems = {
        stem for stem in set(by_stem_images) | set(by_stem_labels)
        if len(by_stem_images.get(stem, [])) > 1 or len(by_stem_labels.get(stem, [])) > 1
    }

    empty_labels: list[dict] = []
    invalid_structure: list[dict] = []
    out_of_range: list[dict] = []
    out_of_bounds: list[dict] = []
    nonpositive: list[dict] = []
    pair_rows: list[dict] = []
    def split_key(path: Path, marker: str) -> tuple[str, ...]:
        parts = path.relative_to(source_root).parts
        marker_index = parts.index(marker)
        return tuple(parts[:marker_index] + parts[marker_index + 1:-1])

    for stem in sorted(matched_stems):
        images = by_stem_images[stem]
        labels = by_stem_labels[stem]
        if len(images) != 1 or len(labels) != 1:
            continue
        image, label = images[0], labels[0]
        pair = {
            "image": image.relative_to(source_root).as_posix(),
            "label": label.relative_to(source_root).as_posix(),
            "same_split_directory": split_key(image, "images") == split_key(label, "labels"),
        }
        pair_rows.append(pair)
        lines = label.read_text(encoding="utf-8").splitlines()
        if not any(line.strip() for line in lines):
            empty_labels.append({"image": pair["image"], "label": pair["label"]})
        for line_number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            parts = line.split()
            if len(parts) != 5:
                invalid_structure.append({
                    "image": pair["image"], "label": pair["label"], "line": line_number,
                    "text": line, "reason": "expected class_id x_center y_center width height",
                })
                continue
            try:
                class_id = int(parts[0])
                x_center, y_center, width, height = (float(value) for value in parts[1:])
            except ValueError:
                invalid_structure.append({
                    "image": pair["image"], "label": pair["label"], "line": line_number,
                    "text": line, "reason": "non-numeric class or coordinate",
                })
                continue
            if not 0 <= class_id <= 31:
                out_of_range.append({
                    "image": pair["image"], "label": pair["label"], "line": line_number,
                    "class_id": class_id,
                })
            if any(not math.isfinite(value) or not 0.0 <= value <= 1.0
                   for value in (x_center, y_center, width, height)):
                out_of_bounds.append({
                    "image": pair["image"], "label": pair["label"], "line": line_number,
                    "text": line,
                })
            if width <= 0.0 or height <= 0.0:
                nonpositive.append({
                    "image": pair["image"], "label": pair["label"], "line": line_number,
                    "text": line, "width": width, "height": height,
                })

    missing_files = [
        {"image": path.relative_to(source_root).as_posix()}
        for stem in sorted(missing_stems) for path in by_stem_images[stem]
    ]
    orphan_files = [
        {"label": path.relative_to(source_root).as_posix()}
        for stem in sorted(orphan_stems) for path in by_stem_labels[stem]
    ]
    ambiguous = [
        {
            "stem": stem,
            "images": [path.relative_to(source_root).as_posix()
                       for path in by_stem_images.get(stem, [])],
            "labels": [path.relative_to(source_root).as_posix()
                       for path in by_stem_labels.get(stem, [])],
        }
        for stem in sorted(ambiguous_stems)
    ]
    quarantine_conflicts = []
    migration_path = source_root / "manifests" / "migration_manifest.json"
    if migration_path.is_file():
        migration = json.loads(migration_path.read_text(encoding="utf-8"))
        for item in migration.get("quarantined_pairs", []):
            quarantine_conflicts.append({
                "image": item.get("copied_image"),
                "label": item.get("copied_label"),
                "source_image": item.get("source_image"),
                "source_label": item.get("source_label"),
                "invalid_lines": item.get("invalid_lines", []),
                "reason": "Quarantined historical pair; not active training data.",
            })

    result = {
        "source_root": str(source_root.resolve()),
        "image_file_count": len(image_paths),
        "annotation_label_file_count": len(label_paths),
        "matching_image_label_pairs": len(pair_rows),
        "images_without_labels": len(missing_files),
        "labels_without_images": len(orphan_files),
        "empty_label_files": len(empty_labels),
        "nonempty_label_files": len(pair_rows) - len(empty_labels),
        "files_with_invalid_line_structure": len({
            item["label"] for item in invalid_structure
        }),
        "invalid_line_details": invalid_structure,
        "files_with_class_ids_outside_historical_0_31": len({
            item["label"] for item in out_of_range
        }),
        "class_id_details": out_of_range,
        "files_with_coordinates_outside_0_1": len({
            item["label"] for item in out_of_bounds
        }),
        "coordinate_details": out_of_bounds,
        "files_with_nonpositive_width_or_height": len({
            item["label"] for item in nonpositive
        }),
        "nonpositive_box_details": nonpositive,
        "ambiguous_stem_count": len(ambiguous),
        "ambiguous_stems": ambiguous,
        "conflicting_or_quarantined_pairs": quarantine_conflicts,
        "pair_split_directory_mismatch_count": sum(
            not pair["same_split_directory"] for pair in pair_rows),
        "missing_image_details": missing_files,
        "orphan_label_details": orphan_files,
        "empty_label_details": empty_labels,
        "matched_pairs": pair_rows,
        "arithmetic": {
            "images": len(pair_rows) + len(missing_files) + sum(
                len(row["images"]) - 1 for row in ambiguous),
            "label_files": len(pair_rows) + len(orphan_files) + sum(
                len(row["labels"]) - 1 for row in ambiguous),
            "paired_empty_plus_nonempty": len(empty_labels) + (
                len(pair_rows) - len(empty_labels)),
        },
    }
    if result["arithmetic"]["images"] != len(image_paths):
        result["arithmetic"]["image_reconciliation_matches"] = False
    else:
        result["arithmetic"]["image_reconciliation_matches"] = True
    if result["arithmetic"]["label_files"] != len(label_paths):
        result["arithmetic"]["label_reconciliation_matches"] = False
    else:
        result["arithmetic"]["label_reconciliation_matches"] = True
    return result


def source_group_evidence(workspace: Path = WORKSPACE, *,
                          bundle_root: Path = ROOT / "training_source" / "bundles",
                          studio_db: Path = ROOT / "TrainingDatasetStudio" / "data" / "studio.sqlite3",
                          newasset_db: Path = ROOT / "data" / "newassetapp.sqlite3") -> dict:
    manifest_path = workspace / "metadata" / "source_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    image_hashes = {item["source_sha256"]: item for item in manifest["images"]}
    verified_edges: list[dict] = []
    exact_source_identity_records: list[dict] = []
    evidence_sources: list[dict] = []

    for bundle_manifest in sorted(bundle_root.glob("*/manifest.json")):
        data = json.loads(bundle_manifest.read_text(encoding="utf-8"))
        for record in data.get("records", []):
            source = record.get("source") or {}
            digest = str(source.get("sha256") or "")
            if digest not in image_hashes:
                continue
            group_id = source.get("source_image_id")
            if group_id is not None:
                exact_source_identity_records.append({
                    "source_sha256": digest,
                    "image_id": image_hashes[digest]["image_id"],
                    "source_image_id": str(group_id),
                    "evidence": f"bundle:{bundle_manifest.parent.name}",
                    "confidence": "source-image identity only; not a grouping relation",
                })
        evidence_sources.append({
            "kind": "local_handoff_manifest",
            "path": str(bundle_manifest.resolve()),
            "records_checked": len(data.get("records", [])),
        })

    if studio_db.is_file():
        connection = sqlite3.connect(f"file:{studio_db.resolve()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                "SELECT source_image_id,source_sha256,source_project_id FROM records"
            ).fetchall()
            matched_rows = 0
            for row in rows:
                digest = str(row["source_sha256"] or "")
                if digest not in image_hashes:
                    continue
                matched_rows += 1
                source_id = row["source_image_id"]
                if source_id is not None:
                    exact_source_identity_records.append({
                        "source_sha256": digest,
                        "image_id": image_hashes[digest]["image_id"],
                        "source_image_id": str(source_id),
                        "source_project_id": row["source_project_id"],
                        "evidence": "read-only Studio record with exact matching source SHA256",
                        "confidence": "source-image identity only; not a grouping relation",
                    })
            evidence_sources.append({
                "kind": "read_only_studio_database",
                "path": str(studio_db.resolve()),
                "records_checked": len(rows),
                "exact_source_hash_matches": matched_rows,
            })
        finally:
            connection.close()

    if newasset_db.is_file():
        connection = sqlite3.connect(f"file:{newasset_db.resolve()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                """SELECT DISTINCT si.content_sha256,si.id AS source_image_id,
                          pg.id AS group_id,pg.name AS group_name
                   FROM source_images si
                   JOIN asset_proposals ap ON ap.source_image_id=si.id
                   JOIN photoshoot_memberships pm ON pm.proposal_id=ap.id
                   JOIN photoshoot_groups pg ON pg.id=pm.group_id"""
            ).fetchall()
            matched_rows = 0
            for row in rows:
                digest = str(row["content_sha256"] or "")
                if digest not in image_hashes:
                    continue
                matched_rows += 1
                verified_edges.append({
                    "source_sha256": digest,
                    "image_id": image_hashes[digest]["image_id"],
                    "candidate_group_id": f"newassetapp-photoshoot-{row['group_id']}",
                    "group_name": row["group_name"],
                    "evidence": "explicit photoshoot membership joined by exact source SHA256",
                    "confidence": "verified source-group relationship",
                })
            evidence_sources.append({
                "kind": "read_only_newassetapp_photoshoot_memberships",
                "path": str(newasset_db.resolve()),
                "membership_groups_checked": len(rows),
                "exact_source_hash_matches": matched_rows,
            })
        finally:
            connection.close()

    # Filename-derived candidates are evidence leads only, never assigned as groups.
    prefix_candidates: dict[str, list[str]] = {}
    for item in manifest["images"]:
        stem = Path(item["original_source_path"]).stem
        match = re.match(r"^([A-Za-z0-9-]+)_", stem)
        if match:
            prefix_candidates.setdefault(
                f"filename-prefix:{match.group(1).casefold()}", []).append(item["image_id"])
    unverified_leads = [
        {"candidate_identifier": key, "image_count": len(value),
         "evidence": "filename prefix only; insufficient to verify shared source identity",
         "assigned_as_group": False}
        for key, value in sorted(prefix_candidates.items())
    ]
    group_members: dict[str, set[str]] = {}
    for edge in verified_edges:
        group_members.setdefault(edge["candidate_group_id"], set()).add(edge["image_id"])
    verified_groups = [
        {"group_id": key, "image_count": len(value), "evidence": "exact source SHA256-linked records"}
        for key, value in sorted(group_members.items()) if value
    ]
    grouped_image_ids = {image_id for value in group_members.values() for image_id in value}
    unresolved = [
        item["image_id"] for item in manifest["images"]
        if item["image_id"] not in grouped_image_ids
    ]
    return {
        "workspace_images": len(manifest["images"]),
        "evidence_sources": evidence_sources,
        "verified_source_groups": verified_groups,
        "verified_source_group_count": len(verified_groups),
        "exact_source_identity_edges": verified_edges,
        "exact_source_identity_records_not_group_evidence": exact_source_identity_records,
        "unverified_filename_prefix_leads": unverified_leads,
        "unresolved_images": len(unresolved),
        "unresolved_image_ids": unresolved,
        "minimum_required_groups": 100,
        "minimum_achievable_from_verified_evidence": len(verified_groups) >= 100,
        "readiness": "blocked" if len(verified_groups) < 100 else "candidate",
        "warning": (
            "Filename-derived candidates are not assigned as groups. No authoritative mapping "
            "currently verifies 100 source groups."
        ),
    }


def remove_unverified_group_assignments(workspace: Path = WORKSPACE) -> int:
    manifest_path = workspace / "metadata" / "source_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    changed = []
    for item in manifest.get("images", []):
        if item.get("source_group") and not item.get("verified_source_group"):
            changed.append({
                "image_id": item["image_id"],
                "previous_source_group": item["source_group"],
                "previous_identity": item.get("source_group_identity"),
            })
            item["source_group"] = None
            item["source_group_identity"] = "unresolved"
            item["verified_source_group"] = False
    if changed:
        manifest.setdefault("source_group_assignment_history", []).append({
            "at": datetime.now(timezone.utc).isoformat(),
            "event": "removed_unverified_filename_group_suggestions",
            "count": len(changed),
            "entries": changed,
        })
        _atomic_json(manifest_path, manifest)
    return len(changed)


def inventory_source() -> dict:
    source_images = sorted(
        path for path in SOURCE_ROOT.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )
    by_hash: dict[str, list[Path]] = {}
    invalid: list[dict] = []
    dimensions: Counter = Counter()
    entries: list[dict] = []
    for image in source_images:
        try:
            digest = sha256_file(image)
            with Image.open(image) as opened:
                opened.verify()
            with Image.open(image) as opened:
                width, height = opened.size
            dimensions[(width, height)] += 1
        except (OSError, UnidentifiedImageError, ValueError) as error:
            invalid.append({"path": str(image.resolve()), "error": f"{type(error).__name__}: {error}"})
            continue
        by_hash.setdefault(digest, []).append(image)
        historical_path = find_historical_label(image)
        historical = validate_historical_label(historical_path)
        entries.append({
            "original_source_path": str(image.resolve()),
            "source_sha256": digest,
            "width": width,
            "height": height,
            "previous_annotation": historical,
            **infer_source_group(image),
        })

    duplicates = [
        {"sha256": digest, "paths": [str(path.resolve()) for path in paths]}
        for digest, paths in sorted(by_hash.items()) if len(paths) > 1
    ]
    unique_entries: dict[str, dict] = {}
    for entry in entries:
        unique_entries.setdefault(entry["source_sha256"], entry)
    return {
        "source_root": str(SOURCE_ROOT.resolve()),
        "source_images": len(source_images),
        "valid_images": len(entries),
        "invalid_images": invalid,
        "unique_images": len(unique_entries),
        "duplicate_groups": len(duplicates),
        "duplicate_extra_files": sum(len(paths) - 1 for paths in [
            item["paths"] for item in duplicates
        ]),
        "previous_annotations_available": sum(
            entry["previous_annotation"]["available"] for entry in entries),
        "previous_annotations_missing": sum(
            not entry["previous_annotation"]["available"] for entry in entries),
        "previous_annotations_invalid": sum(
            entry["previous_annotation"]["status"] != "structurally_valid"
            and entry["previous_annotation"]["status"] != "missing"
            for entry in entries),
        "duplicates": duplicates,
        "dimensions": {f"{width}x{height}": count
                       for (width, height), count in sorted(dimensions.items())},
        "entries": list(unique_entries.values()),
    }


ANNOTATION_STATES = {
    "pending", "annotated", "reviewed", "reviewed_empty", "rejected", "needs_correction",
}


def _atomic_json(path: Path, payload: dict) -> None:
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write_report(directory: Path, stem: str, payload: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{stem}.json"
    if target.exists():
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = directory / f"{stem}_{timestamp}.json"
        suffix = 1
        while target.exists():
            target = directory / f"{stem}_{timestamp}_{suffix}.json"
            suffix += 1
    persisted_payload = dict(payload)
    persisted_payload["report_path"] = str(target)
    _atomic_json(target, persisted_payload)
    return target


def _relative_source_path(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT.resolve()))


def _workspace_has_annotation_work(workspace: Path) -> bool:
    labels_dir = workspace / "labels"
    if labels_dir.exists() and any(path.is_file() for path in labels_dir.rglob("*")):
        return True
    status_path = workspace / "metadata" / "annotation_status.json"
    if not status_path.is_file():
        return False
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    for item in status.get("images", []):
        if (item.get("annotation_status", "pending") != "pending"
                or item.get("review_status", "pending") != "pending"
                or item.get("reviewer")
                or item.get("reviewed_at")
                or item.get("revision_history")):
            return True
    return False


def _copy_workspace_image(source: Path, images_dir: Path, digest: str) -> Path:
    candidate = images_dir / f"{digest[:16]}{source.suffix.lower()}"
    if candidate.exists() and sha256_file(candidate) != digest:
        candidate = images_dir / f"{digest}{source.suffix.lower()}"
    if candidate.exists():
        if sha256_file(candidate) != digest:
            raise FileExistsError(f"Refusing to overwrite workspace image: {candidate}")
    else:
        shutil.copy2(source, candidate)
    if sha256_file(candidate) != digest:
        raise IOError(f"Copied image hash mismatch: {candidate}")
    return candidate


def _new_manifest_entry(entry: dict, workspace: Path, *, revision_of: str | None = None) -> dict:
    original = Path(entry["original_source_path"])
    digest = entry["source_sha256"]
    workspace_path = _copy_workspace_image(original, workspace / "images", digest)
    with Image.open(workspace_path) as opened:
        width, height = opened.size
    if (width, height) != (entry["width"], entry["height"]):
        raise IOError(f"Copied image dimensions changed: {workspace_path}")
    historical = entry["previous_annotation"]
    historical_path = find_historical_label(original) if historical["available"] else None
    return {
        "image_id": f"sha256-{digest}",
        "original_source_path": str(original.resolve()),
        "source_sha256": digest,
        "workspace_image_path": str(workspace_path.resolve()),
        "workspace_image_relative_path": workspace_path.relative_to(workspace).as_posix(),
        "width": width,
        "height": height,
        "source_group": None,
        "source_group_identity": "unavailable",
        "verified_source_group": False,
        "previous_annotation_available": historical["available"],
        "previous_annotation_status": historical["status"],
        "previous_annotation_path": str(historical_path.resolve()) if historical_path else None,
        "previous_annotation_sha256": historical["sha256"],
        "previous_annotation_historical_only": True,
        "annotation_status": "pending",
        "review_status": "pending",
        "reviewer": None,
        "last_review_timestamp": None,
        "label_path": None,
        "explicit_empty_review": False,
        "source_revision_of": revision_of,
        "source_currently_present": True,
    }


def synchronize_workspace(workspace: Path = WORKSPACE) -> dict:
    if not workspace.is_dir():
        raise FileNotFoundError(f"Cannot sync missing annotation workspace: {workspace}")
    manifest_path = workspace / "metadata" / "source_manifest.json"
    status_path = workspace / "metadata" / "annotation_status.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    status = json.loads(status_path.read_text(encoding="utf-8"))
    if manifest.get("registry_id") != "newassetapp_yolo_detector_v1":
        raise ValueError("Workspace registry identity differs; sync aborted.")

    registry = load_registry()
    if json.loads((workspace / "metadata" / "registry_snapshot.json").read_text(
            encoding="utf-8")) != registry:
        raise ValueError("Workspace registry snapshot differs from the approved registry; sync aborted.")
    inventory = inventory_source()
    existing = manifest.get("images", [])
    existing_by_path: dict[str, list[dict]] = {}
    existing_by_hash = {item["source_sha256"]: item for item in existing}
    for item in existing:
        existing_by_path.setdefault(str(Path(item["original_source_path"]).resolve()).casefold(), []).append(item)

    old_status = {item["image_id"]: item for item in status.get("images", [])}
    new_images: list[dict] = []
    new_status: list[dict] = []
    changed_revisions: list[dict] = []
    present_paths = set()
    for source_entry in inventory["entries"]:
        original_path = str(Path(source_entry["original_source_path"]).resolve())
        normalized_path = original_path.casefold()
        present_paths.add(normalized_path)
        digest = source_entry["source_sha256"]
        if digest in existing_by_hash:
            existing_by_hash[digest]["source_currently_present"] = True
            continue

        same_path = existing_by_path.get(normalized_path, [])
        revision_of = same_path[0]["image_id"] if same_path else None
        fresh = _new_manifest_entry(source_entry, workspace, revision_of=revision_of)
        if revision_of:
            old_entry = same_path[0]
            old_entry["source_currently_present"] = True
            revision = {
                "detected_at": datetime.now(timezone.utc).isoformat(),
                "new_source_sha256": digest,
                "new_image_id": fresh["image_id"],
                "review_required": True,
                "reason": "Source bytes changed; this revision requires explicit annotation review.",
            }
            old_entry.setdefault("source_revisions", []).append(revision)
            changed_revisions.append({
                "image_id": old_entry["image_id"],
                "original_source_path": original_path,
                "old_sha256": old_entry["source_sha256"],
                "new_sha256": digest,
                "new_image_id": fresh["image_id"],
            })
        existing.append(fresh)
        existing_by_hash[digest] = fresh
        existing_by_path.setdefault(normalized_path, []).append(fresh)
        new_images.append(fresh)
        new_status.append({
            "image_id": fresh["image_id"],
            "workspace_image_relative_path": fresh["workspace_image_relative_path"],
            "annotation_status": "pending",
            "review_status": "pending",
            "reviewer": None,
            "reviewed_at": None,
            "last_review_timestamp": None,
            "label_relative_path": None,
            "annotation_sha256": None,
            "reviewed_annotation_sha256": None,
            "explicit_empty_review": False,
            "revision_history": [],
            "source_revision_of": revision_of,
        })

    disappeared = []
    for item in existing:
        path_key = str(Path(item["original_source_path"]).resolve()).casefold()
        is_present = path_key in present_paths
        item["source_currently_present"] = is_present
        if not is_present:
            disappeared.append({
                "image_id": item["image_id"],
                "original_source_path": item["original_source_path"],
                "source_sha256": item["source_sha256"],
                "workspace_retained": Path(item["workspace_image_path"]).is_file(),
            })

    # Keep any unknown status entries intact; append status only for new content.
    status_images = status.setdefault("images", [])
    known_status_ids = {item["image_id"] for item in status_images}
    for item in new_status:
        if item["image_id"] not in known_status_ids:
            status_images.append(item)
    for item in status_images:
        item.setdefault("annotation_status", "pending")
        item.setdefault("review_status", item["annotation_status"])
        item.setdefault("reviewer", None)
        item.setdefault("reviewed_at", item.get("last_review_timestamp"))
        item.setdefault("last_review_timestamp", item.get("reviewed_at"))
        item.setdefault("label_relative_path", item.get("label_path"))
        item.setdefault("annotation_sha256", None)
        item.setdefault("reviewed_annotation_sha256", None)
        item.setdefault("explicit_empty_review", False)
        item.setdefault("revision_history", [])
    status["schema_version"] = max(int(status.get("schema_version", 1)), 2)
    status["states"] = sorted(ANNOTATION_STATES)
    status["missing_label_rule"] = "Missing label means pending annotation, never a negative."
    status["empty_label_rule"] = (
        "An empty label is reviewed only with status reviewed_empty and explicit reviewer confirmation."
    )
    manifest["images"] = existing
    manifest["source_inventory"] = {
        **manifest.get("source_inventory", {}),
        "last_sync_at": datetime.now(timezone.utc).isoformat(),
        "current_source_image_count": inventory["source_images"],
        "new_images_added": len(new_images),
        "changed_source_revisions": changed_revisions,
        "source_images_missing_from_current_collection": disappeared,
        "missing_source_count": len(disappeared),
    }
    _atomic_json(manifest_path, manifest)
    _atomic_json(status_path, status)
    sync_report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_images_added": len(new_images),
        "changed_source_revisions": changed_revisions,
        "source_images_missing_from_current_collection": disappeared,
        "all_existing_workspace_files_preserved": True,
        "existing_statuses_preserved": True,
    }
    sync_report["report_path"] = str(_write_report(
        workspace / "metadata", "sync_report", sync_report))
    return sync_report


def _validate_label_file(label_path: Path, width: int, height: int) -> list[dict]:
    errors: list[dict] = []
    try:
        lines = label_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        return [{"code": "label_unreadable", "error": str(error)}]
    for line_number, line in enumerate(lines, 1):
        parts = line.split()
        if len(parts) != 5:
            errors.append({"code": "invalid_line_structure", "line": line_number})
            continue
        try:
            class_id = int(parts[0])
            x_center, y_center, box_width, box_height = map(float, parts[1:])
        except ValueError:
            errors.append({"code": "invalid_numeric_value", "line": line_number})
            continue
        values = (x_center, y_center, box_width, box_height)
        if class_id < 0 or class_id >= 31:
            errors.append({"code": "class_id_out_of_range", "line": line_number,
                           "class_id": class_id})
        if not all(math.isfinite(value) for value in values):
            errors.append({"code": "non_finite_coordinate", "line": line_number})
        elif (not all(0.0 <= value <= 1.0 for value in values)
              or box_width <= 0.0 or box_height <= 0.0
              or x_center - box_width / 2 < 0.0
              or x_center + box_width / 2 > 1.0
              or y_center - box_height / 2 < 0.0
              or y_center + box_height / 2 > 1.0):
            errors.append({"code": "invalid_normalized_box", "line": line_number})
    return errors


def _save_review_event(workspace: Path, event: dict) -> None:
    audit_path = workspace / "metadata" / "annotation_review_audit.jsonl"
    with audit_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


def set_review_status(workspace: Path, image_id: str, new_state: str,
                      reviewer: str, *, confirm_empty: bool = False) -> dict:
    if new_state not in ANNOTATION_STATES:
        raise ValueError(f"Unsupported annotation state: {new_state}")
    if not reviewer.strip():
        raise ValueError("Reviewer identity is required.")
    manifest_path = workspace / "metadata" / "source_manifest.json"
    status_path = workspace / "metadata" / "annotation_status.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    status = json.loads(status_path.read_text(encoding="utf-8"))
    manifest_entry = next((item for item in manifest["images"]
                           if item["image_id"] == image_id), None)
    status_entry = next((item for item in status["images"]
                         if item["image_id"] == image_id), None)
    if manifest_entry is None or status_entry is None:
        raise ValueError(f"Unknown workspace image ID: {image_id}")

    label_path = workspace / "labels" / (
        Path(manifest_entry["workspace_image_relative_path"]).stem + ".txt")
    label_exists = label_path.is_file()
    label_hash = sha256_file(label_path) if label_exists else None
    previous_state = status_entry.get("annotation_status", "pending")
    previous_hash = status_entry.get("annotation_sha256")
    now = datetime.now(timezone.utc).isoformat()

    if new_state == "pending":
        if previous_state != "pending":
            raise ValueError(
                "Reviewed or annotated work cannot be reset to pending; use needs_correction."
            )
        if label_exists:
            raise ValueError("Cannot mark an image pending while a label file exists.")
        label_relative = None
        label_hash = None
    elif new_state == "reviewed_empty":
        if not confirm_empty:
            raise ValueError("Use --confirm-empty to record a manually reviewed negative image.")
        if not label_exists or label_path.read_text(encoding="utf-8").strip():
            raise ValueError("reviewed_empty requires an existing empty label file.")
        label_relative = label_path.relative_to(workspace).as_posix()
    elif new_state == "annotated":
        if not label_exists or not label_path.read_text(encoding="utf-8").strip():
            raise ValueError("annotated requires a non-empty YOLO label file.")
        errors = _validate_label_file(label_path, manifest_entry["width"], manifest_entry["height"])
        if errors:
            raise ValueError(f"Label validation failed: {json.dumps(errors)}")
        label_relative = label_path.relative_to(workspace).as_posix()
    elif new_state == "reviewed":
        if not label_exists or not label_path.read_text(encoding="utf-8").strip():
            raise ValueError("reviewed requires a non-empty YOLO label file.")
        errors = _validate_label_file(label_path, manifest_entry["width"], manifest_entry["height"])
        if errors:
            raise ValueError(f"Label validation failed: {json.dumps(errors)}")
        label_relative = label_path.relative_to(workspace).as_posix()
    elif new_state in {"rejected", "needs_correction"}:
        label_relative = label_path.relative_to(workspace).as_posix() if label_exists else None
        if label_exists and label_path.read_text(encoding="utf-8").strip():
            errors = _validate_label_file(label_path, manifest_entry["width"], manifest_entry["height"])
            if errors and new_state == "rejected":
                raise ValueError(f"Existing label is invalid: {json.dumps(errors)}")
    else:
        raise ValueError(f"Unsupported annotation state: {new_state}")

    if previous_state in {"reviewed", "reviewed_empty"} and previous_hash != label_hash:
        status_entry.setdefault("revision_history", []).append({
            "event": "review_invalidated_by_label_change",
            "at": now,
            "previous_annotation_sha256": previous_hash,
            "current_annotation_sha256": label_hash,
            "previous_state": previous_state,
        })
    event = {
        "image_id": image_id,
        "at": now,
        "reviewer": reviewer,
        "previous_state": previous_state,
        "new_state": new_state,
        "previous_annotation_sha256": previous_hash,
        "annotation_sha256": label_hash,
        "label_relative_path": label_relative,
        "explicit_empty_review": bool(new_state == "reviewed_empty" and confirm_empty),
    }
    status_entry.update({
        "annotation_status": new_state,
        "review_status": new_state,
        "reviewer": reviewer,
        "reviewed_at": now if new_state in {"reviewed", "reviewed_empty"} else None,
        "last_review_timestamp": now,
        "label_relative_path": label_relative,
        "annotation_sha256": label_hash,
        "reviewed_annotation_sha256": (
            label_hash if new_state in {"reviewed", "reviewed_empty"} else None),
        "explicit_empty_review": bool(new_state == "reviewed_empty" and confirm_empty),
        "revision_history": status_entry.get("revision_history", []),
    })
    _save_review_event(workspace, event)
    _atomic_json(status_path, status)
    return event


def prepare(force: bool = False) -> dict:
    if WORKSPACE.exists():
        if force and _workspace_has_annotation_work(WORKSPACE):
            raise FileExistsError(
                "Forced refresh refused: annotation labels or review state exist. "
                "No workspace content was changed; use --sync for non-destructive additions."
            )
        raise FileExistsError(
            f"Annotation workspace already exists: {WORKSPACE}. "
            "Refresh never replaces an existing workspace; use --sync."
        )

    registry = load_registry()
    classes = ordered_classes(registry)
    checkpoint_before = sha256_file(CHECKPOINT)
    registry_before = sha256_file(REGISTRY_PATH)

    inventory = inventory_source()
    (WORKSPACE / "images").mkdir(parents=True)
    (WORKSPACE / "labels").mkdir(parents=True)
    (WORKSPACE / "metadata").mkdir(parents=True)
    (WORKSPACE / "config").mkdir(parents=True)

    staged: list[dict] = []
    duplicate_source_paths = {
        str(Path(path).resolve())
        for group in inventory["duplicates"]
        for path in group["paths"]
    }
    for entry in inventory["entries"]:
        original = Path(entry["original_source_path"])
        digest = entry["source_sha256"]
        workspace_name = f"{digest[:16]}{original.suffix.lower()}"
        workspace_path = WORKSPACE / "images" / workspace_name
        shutil.copy2(original, workspace_path)
        if sha256_file(workspace_path) != digest:
            raise IOError(f"Copied image hash mismatch: {workspace_path}")
        with Image.open(workspace_path) as opened:
            width, height = opened.size
        if (width, height) != (entry["width"], entry["height"]):
            raise IOError(f"Copied image dimensions changed: {workspace_path}")

        stable_id = f"sha256-{digest}"
        historical = entry["previous_annotation"]
        source_group = entry["source_group"]
        staged.append({
            "image_id": stable_id,
            "original_source_path": str(original.resolve()),
            "source_sha256": digest,
            "workspace_image_path": str(workspace_path.resolve()),
            "workspace_image_relative_path": str(workspace_path.relative_to(WORKSPACE)).replace("\\", "/"),
            "width": width,
            "height": height,
            "source_group": source_group,
            "source_group_identity": entry["source_group_identity"],
            "verified_source_group": entry["verified_source_group"],
            "previous_annotation_available": historical["available"],
            "previous_annotation_status": historical["status"],
            "previous_annotation_path": (
                find_historical_label(original).resolve().as_posix()
                if historical["available"] else None
            ),
            "previous_annotation_sha256": historical["sha256"],
            "previous_annotation_historical_only": True,
            "annotation_status": "pending",
            "review_status": "pending",
            "reviewer": None,
            "last_review_timestamp": None,
            "label_path": None,
            "explicit_empty_review": False,
        })

    (WORKSPACE / "metadata" / "source_manifest.json").write_text(
        json.dumps({
            "workspace": "yolo_detector_v1_manual",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "registry_id": registry["registry_id"],
            "registry_version": registry["schema_version"],
            "source_inventory": {
                "source_root": inventory["source_root"],
                "source_images": inventory["source_images"],
                "valid_images": inventory["valid_images"],
                "invalid_image_count": len(inventory["invalid_images"]),
                "invalid_images": inventory["invalid_images"],
                "unique_images": inventory["unique_images"],
                "duplicate_groups": inventory["duplicate_groups"],
                "duplicate_extra_files": inventory["duplicate_extra_files"],
                "duplicate_groups_detail": inventory["duplicates"],
                "dimensions": inventory["dimensions"],
                "previous_annotations_available": inventory["previous_annotations_available"],
                "previous_annotations_missing": inventory["previous_annotations_missing"],
                "previous_annotations_invalid": inventory["previous_annotations_invalid"],
            },
            "images": staged,
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (WORKSPACE / "metadata" / "annotation_status.json").write_text(
        json.dumps({
            "schema_version": 2,
            "states": sorted(ANNOTATION_STATES),
            "missing_label_rule": "Missing label means annotation pending; never infer a negative.",
            "empty_label_rule": "An empty label is reviewed only with status reviewed_empty and explicit reviewer confirmation.",
            "images": [
                {
                    "image_id": item["image_id"],
                    "workspace_image_relative_path": item["workspace_image_relative_path"],
                    "annotation_status": item["annotation_status"],
                    "review_status": item["review_status"],
                    "reviewer": item["reviewer"],
                    "reviewed_at": None,
                    "last_review_timestamp": item["last_review_timestamp"],
                    "label_relative_path": item["label_path"],
                    "annotation_sha256": None,
                    "reviewed_annotation_sha256": None,
                    "explicit_empty_review": item["explicit_empty_review"],
                    "revision_history": [],
                }
                for item in staged
            ],
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    shutil.copy2(REGISTRY_PATH, WORKSPACE / "metadata" / "registry_snapshot.json")
    (WORKSPACE / "metadata" / "classes.txt").write_text(
        "\n".join(classes) + "\n", encoding="utf-8")
    (WORKSPACE / "config" / "dataset.yaml").write_text(
        "\n".join([
            "path: .",
            "train: images",
            "val: images",
            "test: images",
            f"nc: {len(classes)}",
            "names:",
            *[f"  {index}: {name}" for index, name in enumerate(classes)],
            "",
        ]),
        encoding="utf-8",
    )
    (WORKSPACE / "README.md").write_text(
        "\n".join([
            "# YOLO detector v1 manual annotation workspace",
            "",
            "This workspace contains unreviewed source copies only.",
            "The labels/ directory starts empty and must stay empty for images that have not been annotated.",
            "Do not copy or remap the historical 32-class labels.",
            "Missing labels mean pending, not negative.",
            "An empty label requires explicit manual reviewed status and explicit_empty_review=true.",
            "X-AnyLabeling is not installed. Use only a verified YOLO TXT workflow, with classes.txt in the exact registry order.",
            "After manual annotation and review, export only into labels/ and update annotation_status.json.",
            "",
            "No model inference or training is performed in this workspace.",
        ]) + "\n",
        encoding="utf-8",
    )

    historical_refs = []
    for entry in inventory["entries"]:
        historical_refs.append({
            "image_id": f"sha256-{entry['source_sha256']}",
            "source_sha256": entry["source_sha256"],
            "historical_label": entry["previous_annotation"],
        })
    (WORKSPACE / "metadata" / "historical_annotation_references.json").write_text(
        json.dumps({
            "policy": "Historical labels are reference-only; never reuse or remap them as reviewed approved annotations.",
            "registry_mapping": "32-class legacy, not active",
            "references": historical_refs,
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    report = {
        "workspace": str(WORKSPACE.resolve()),
        "registry_id": registry["registry_id"],
        "registry_class_count": len(classes),
        "registry_sha256": sha256_file(REGISTRY_PATH),
        "classes": [{"id": index, "name": name} for index, name in enumerate(classes)],
        "source_inventory": inventory["source_inventory"] if "source_inventory" in inventory else {
            "source_images": inventory["source_images"],
            "valid_images": inventory["valid_images"],
            "invalid_image_count": len(inventory["invalid_images"]),
            "unique_images": inventory["unique_images"],
            "duplicate_groups": inventory["duplicate_groups"],
            "duplicate_extra_files": inventory["duplicate_extra_files"],
        },
        "staged_unique_images": len(staged),
        "checkpoint_sha256_before": checkpoint_before,
        "checkpoint_sha256_after": sha256_file(CHECKPOINT),
        "checkpoint_unchanged": checkpoint_before == sha256_file(CHECKPOINT),
        "registry_unchanged": registry_before == sha256_file(REGISTRY_PATH),
    }
    (WORKSPACE / "metadata" / "preparation_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def validate(workspace: Path = WORKSPACE) -> dict:
    manifest = json.loads((workspace / "metadata" / "source_manifest.json").read_text(encoding="utf-8"))
    status = json.loads((workspace / "metadata" / "annotation_status.json").read_text(encoding="utf-8"))
    registry = json.loads((workspace / "metadata" / "registry_snapshot.json").read_text(encoding="utf-8"))
    classes = (workspace / "metadata" / "classes.txt").read_text(encoding="utf-8").splitlines()
    approved = load_registry()
    failures: list[dict] = []

    if registry != approved:
        failures.append({"code": "registry_snapshot_mismatch", "source": "registry_snapshot.json"})
    if classes != ordered_classes(approved):
        failures.append({"code": "classes_order_mismatch", "source": "classes.txt"})

    status_items = status.get("images", [])
    status_by_id = {item["image_id"]: item for item in status_items}
    if len(status_by_id) != len(status_items):
        failures.append({"code": "duplicate_status_image_ids"})
    source_groups: Counter = Counter()
    verified_source_groups: set[str] = set()
    unreviewed = 0
    reviewed_empty = 0
    status_changed = False
    expected_label_paths: set[Path] = set()
    valid_label_images = 0
    for item in manifest["images"]:
        image_path = Path(item["workspace_image_path"])
        if not image_path.is_file():
            failures.append({"code": "missing_workspace_image", "image_id": item["image_id"]})
            continue
        actual = sha256_file(image_path)
        if actual != item["source_sha256"]:
            failures.append({"code": "source_sha256_mismatch", "image_id": item["image_id"],
                             "source": str(image_path)})
        try:
            with Image.open(image_path) as opened:
                size = opened.size
        except (OSError, UnidentifiedImageError) as error:
            failures.append({"code": "invalid_workspace_image", "image_id": item["image_id"],
                             "error": str(error)})
            continue
        if size != (item["width"], item["height"]):
            failures.append({"code": "image_dimension_mismatch", "image_id": item["image_id"]})
        state = status_by_id.get(item["image_id"])
        if not state:
            failures.append({"code": "missing_status_entry", "image_id": item["image_id"]})
            continue
        if item.get("source_group") and item.get("verified_source_group"):
            source_groups[str(item["source_group"])] += 1
            verified_source_groups.add(str(item["source_group"]))
        annotation_state = state.get("annotation_status", "pending")
        if annotation_state not in ANNOTATION_STATES:
            failures.append({"code": "unknown_annotation_status", "image_id": item["image_id"],
                             "status": annotation_state})
            unreviewed += 1
            continue
        if annotation_state not in {"reviewed", "reviewed_empty"}:
            unreviewed += 1
        label_relative_path = state.get("label_relative_path")
        if label_relative_path is not None:
            label_path = (workspace / label_relative_path).resolve()
            if (workspace.resolve() / "labels").resolve() not in label_path.parents:
                failures.append({"code": "label_path_outside_workspace_labels",
                                 "image_id": item["image_id"], "source": str(label_path)})
                continue
            expected_label_paths.add(label_path)
            if not label_path.is_file():
                failures.append({"code": "missing_label_file", "image_id": item["image_id"],
                                 "source": str(label_path)})
                continue
            current_label_hash = sha256_file(label_path)
            reviewed_hash = state.get("reviewed_annotation_sha256")
            if (annotation_state in {"reviewed", "reviewed_empty"}
                    and reviewed_hash != current_label_hash):
                event = {
                    "image_id": item["image_id"],
                    "at": datetime.now(timezone.utc).isoformat(),
                    "reviewer": "validator",
                    "event": "review_invalidated_by_label_change",
                    "previous_state": annotation_state,
                    "previous_annotation_sha256": reviewed_hash,
                    "annotation_sha256": current_label_hash,
                }
                _save_review_event(workspace, event)
                state.setdefault("revision_history", []).append(event)
                state["annotation_status"] = "needs_correction"
                state["review_status"] = "stale"
                state["annotation_sha256"] = current_label_hash
                status_changed = True
                annotation_state = "needs_correction"
                unreviewed += 1
            text = label_path.read_text(encoding="utf-8")
            is_empty = not text.strip()
            if is_empty and not (
                    annotation_state == "reviewed_empty"
                    and state["explicit_empty_review"] is True):
                failures.append({"code": "empty_label_without_explicit_review",
                                 "image_id": item["image_id"]})
            if is_empty and (
                    annotation_state == "reviewed_empty"
                    and state["explicit_empty_review"] is True):
                reviewed_empty += 1
            if not is_empty:
                if annotation_state == "reviewed_empty":
                    failures.append({"code": "reviewed_empty_has_nonempty_label",
                                     "image_id": item["image_id"]})
                label_errors = _validate_label_file(label_path, item["width"], item["height"])
                for error in label_errors:
                    failures.append({"code": error["code"], "image_id": item["image_id"],
                                     "source": str(label_path), **error})
                if not label_errors:
                    valid_label_images += 1
            if annotation_state == "reviewed":
                if is_empty:
                    failures.append({"code": "reviewed_label_is_empty",
                                     "image_id": item["image_id"]})
                if state.get("reviewed_annotation_sha256") != current_label_hash:
                    failures.append({"code": "review_hash_mismatch", "image_id": item["image_id"]})
                if not state.get("reviewed_at") or not state.get("reviewer"):
                    failures.append({"code": "review_provenance_missing", "image_id": item["image_id"]})
            if annotation_state == "reviewed_empty":
                if not is_empty or not state.get("explicit_empty_review"):
                    failures.append({"code": "reviewed_empty_confirmation_missing",
                                     "image_id": item["image_id"]})
                if not state.get("reviewed_at") or not state.get("reviewer"):
                    failures.append({"code": "review_provenance_missing", "image_id": item["image_id"]})
        elif annotation_state in {"annotated", "reviewed", "reviewed_empty"}:
            failures.append({"code": "annotation_status_without_label_file",
                             "image_id": item["image_id"], "status": annotation_state})
        elif annotation_state == "rejected":
            continue
        else:
            failures.append({"code": "annotation_pending_label_missing",
                             "image_id": item["image_id"]})

    labels_dir = workspace / "labels"
    actual_label_paths = {
        path.resolve() for path in labels_dir.rglob("*.txt") if path.is_file()
    } if labels_dir.is_dir() else set()
    for path in sorted(actual_label_paths - expected_label_paths):
        failures.append({"code": "untracked_label_file", "source": str(path)})

    if status_changed:
        _atomic_json(workspace / "metadata" / "annotation_status.json", status)

    annotation_complete = (
        unreviewed == 0
        and all(state.get("annotation_status") in {"reviewed", "reviewed_empty"}
                for state in status_items)
    )
    labels_valid = not any(item["code"].startswith(("invalid_", "class_id_", "non_finite"))
                           or item["code"] in {"empty_label_without_explicit_review",
                                               "reviewed_empty_has_nonempty_label"}
                           for item in failures)
    source_group_ready = len(verified_source_groups) >= 100
    split_manifest = workspace / "metadata" / "split_manifest.json"
    split_checks_passed = False
    if split_manifest.is_file():
        split_data = json.loads(split_manifest.read_text(encoding="utf-8"))
        group_splits: dict[str, set[str]] = {}
        assignments = split_data.get("assignments", [])
        assigned_image_ids = [item.get("image_id") for item in assignments]
        expected_image_ids = {
            item["image_id"] for item in status_items
            if item.get("annotation_status") in {"reviewed", "reviewed_empty"}
        }
        split_names_valid = all(
            item.get("split") in {"train", "validation", "test"}
            for item in assignments
        )
        split_coverage_valid = (
            len(assigned_image_ids) == len(set(assigned_image_ids))
            and set(assigned_image_ids) == expected_image_ids
        )
        for assignment in assignments:
            group = assignment.get("source_group")
            split_name = assignment.get("split")
            if group:
                group_splits.setdefault(group, set()).add(split_name)
        leakage = {group: sorted(splits) for group, splits in group_splits.items()
                   if len(splits) > 1}
        split_checks_passed = bool(
            split_data.get("validated") is True and not leakage
            and split_names_valid and split_coverage_valid
        )
        if leakage:
            failures.append({"code": "source_group_split_leakage", "groups": leakage})
        if not split_names_valid:
            failures.append({"code": "invalid_split_name"})
        if not split_coverage_valid:
            failures.append({"code": "split_image_coverage_mismatch"})

    report = {
        "passed": not failures,
        "failure_count": len(failures),
        "failures": failures,
        "registered_images": len(manifest["images"]),
        "source_group_count": len(verified_source_groups),
        "source_group_counts": dict(sorted(source_groups.items())),
        "minimum_source_groups": 100,
        "verified_source_group_count": len(verified_source_groups),
        "source_group_requirement_met": source_group_ready,
        "unreviewed_images": unreviewed,
        "reviewed_empty_images": reviewed_empty,
        "valid_label_images": valid_label_images,
        "annotation_complete": annotation_complete,
        "labels_valid": labels_valid,
        "source_group_leakage_check_passed": split_checks_passed,
        "missing_label_images": sum(
            item.get("label_relative_path") is None for item in status_items),
        "colab_ready": bool(
            not failures and annotation_complete and labels_valid
            and source_group_ready and split_checks_passed),
        "colab_ready_reason": (
            "One or more annotation, validation, source-group, or split requirements are not satisfied."
            if failures or not annotation_complete or not labels_valid
            or not source_group_ready or not split_checks_passed
            else "All current readiness gates passed."
        ),
        "annotation_status_counts": dict(Counter(
            item.get("annotation_status", "pending") for item in status_items)),
        "review_status_counts": dict(Counter(
            item.get("review_status", item.get("annotation_status", "pending"))
            for item in status_items)),
    }
    report["report_path"] = str(_write_report(
        workspace / "metadata", "validation_report", report))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=["prepare", "sync", "validate", "audit", "groups", "review-status"],
    )
    parser.add_argument("--workspace", type=Path, default=WORKSPACE)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--image-id")
    parser.add_argument("--status", choices=sorted(ANNOTATION_STATES))
    parser.add_argument("--reviewer")
    parser.add_argument("--confirm-empty", action="store_true")
    arguments = parser.parse_args()
    try:
        if arguments.action == "prepare":
            if arguments.workspace.resolve() != WORKSPACE.resolve():
                raise ValueError("Custom workspaces are supported through the Python API, not this CLI.")
            report = prepare(force=arguments.force)
            validation = validate(arguments.workspace)
            print(json.dumps({**report, "validation": validation}, indent=2))
            return 0 if validation["passed"] else 1
        if arguments.action == "sync":
            report = synchronize_workspace(arguments.workspace)
            removed = remove_unverified_group_assignments(arguments.workspace)
            groups = source_group_evidence(arguments.workspace)
            _write_report(arguments.workspace / "metadata", "source_group_evidence_report", groups)
            report["unverified_group_assignments_removed"] = removed
            print(json.dumps(report, indent=2))
            return 0
        if arguments.action == "validate":
            report = validate(arguments.workspace)
            print(json.dumps(report, indent=2))
            return 0 if report["passed"] else 1
        if arguments.action == "audit":
            report = audit_historical_inventory()
            _write_report(arguments.workspace / "metadata", "historical_inventory_audit", report)
            print(json.dumps(report, indent=2))
            return 0
        if arguments.action == "groups":
            removed = remove_unverified_group_assignments(arguments.workspace)
            report = source_group_evidence(arguments.workspace)
            report["unverified_group_assignments_removed"] = removed
            _write_report(arguments.workspace / "metadata", "source_group_evidence_report", report)
            print(json.dumps(report, indent=2))
            return 0
        if arguments.action == "review-status":
            if not arguments.image_id or not arguments.status or not arguments.reviewer:
                raise ValueError(
                    "review-status requires --image-id, --status, and --reviewer.")
            event = set_review_status(
                arguments.workspace, arguments.image_id, arguments.status,
                arguments.reviewer, confirm_empty=arguments.confirm_empty)
            report = validate(arguments.workspace)
            print(json.dumps({"event": event, "readiness": report}, indent=2))
            return 0 if report["passed"] else 1
        raise ValueError(f"Unknown action: {arguments.action}")
    except (FileExistsError, OSError, ValueError, json.JSONDecodeError) as error:
        print(f"Workspace operation failed: {type(error).__name__}: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
