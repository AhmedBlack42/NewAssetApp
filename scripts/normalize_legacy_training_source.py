from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "training_source" / "imports" / "legacy_train_data" / "20261129T161648Z"
PAYLOAD = SNAPSHOT / "payload"
CANONICAL_ROOT = ROOT / "training_source"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
LEGACY_YOLO_REGISTRY = "legacy_yolo_32_class_best_pt"
SHARED_MODEL_ID = "unified_body_images_fullbody_cnn"
SHARED_MODEL_VERSION = "v2_five_head_shared_backbone_untrained"
SHARED_REGISTRY_ID = "newassetapp_unified_body_images_fullbody"
SHARED_REGISTRY_VERSION = "v2_five_head_shared_backbone_untrained"
NORMALIZER_ID = "legacy_training_source_normalizer"
NORMALIZER_VERSION = "2"
HEADS = ("fullbody", "body_images", "portrait", "arousal", "corruption")
APPROVED_ALIASES = {
    "fullbody_lingerie": (22, "fullbody_underwear"),
    "fullbody_casual": (20, "fullbody_clothed"),
}
AMBIGUOUS_YOLO = {
    "location_outdoor": {
        "target_options": [{"id": 27, "name": "location_park"},
                           {"id": 28, "name": "location_beach"}],
        "reason": "human_choice_required",
    },
    "fullbody_swim": {
        "target_options": [{"id": 17, "name": "fullbody_swimsuit"},
                           {"id": 18, "name": "fullbody_bikini"}],
        "reason": "human_choice_required",
    },
    "fullbody_topless": {
        "target_options": [{"id": 21, "name": "fullbody_bare"}],
        "reason": "review_required_preserve_fullbody_state",
        "fullbody_state": "topless",
    },
    "fullbody_bottomless": {
        "target_options": [{"id": 21, "name": "fullbody_bare"}],
        "reason": "review_required_preserve_fullbody_state",
        "fullbody_state": "bottomless",
    },
}


def canonical_json(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _relative_snapshot_path(path: str) -> Path:
    normalized = str(path).replace("\\", "/")
    if normalized.startswith("train_data/"):
        normalized = normalized[len("train_data/"):]
    relative = PurePosixPath(normalized)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError(f"Unsafe snapshot-relative path: {path}")
    return Path(*relative.parts)


def _dataset_version(dataset_id: str, source_identity: dict, records: list[dict],
                     target_identity: dict,
                     supplemental_identity: dict | None = None) -> tuple[str, str]:
    fingerprint = hashlib.sha256(canonical_json({
        "dataset_id": dataset_id,
        "source_identity": source_identity,
        "target_identity": target_identity,
        "records": records,
        "supplemental_identity": supplemental_identity or {},
    })).hexdigest()
    return f"v1-{fingerprint[:16]}", fingerprint


def _copy_verified(source: Path, destination: Path, expected_sha256: str) -> None:
    if not source.is_file() or source.is_symlink():
        raise ValueError(f"Snapshot media is missing or is a symbolic link: {source}")
    actual = sha256_file(source)
    if actual.casefold() != expected_sha256.casefold():
        raise ValueError(f"Snapshot media hash differs from its manifest: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if sha256_file(destination).casefold() != actual.casefold():
            raise ValueError(f"Canonical media hash collision: {destination}")
        return
    with source.open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
    if sha256_file(destination).casefold() != actual.casefold():
        raise ValueError(f"Copied canonical media failed SHA256 verification: {destination}")


def _body_images_target_state(target: object) -> dict:
    if not isinstance(target, dict):
        return {
            "state": "invalid" if target is not None else "missing",
            "value": None,
            "evaluated": False,
        }
    value = target.get("target")
    evaluated = target.get("evaluated")
    if not isinstance(evaluated, bool) or (evaluated and not isinstance(value, bool)):
        return {"state": "invalid", "value": None, "evaluated": False}
    if not evaluated:
        return {"state": "pending", "value": None, "evaluated": False}
    if value:
        return {"state": "positive", "value": True, "evaluated": True}
    return {"state": "explicit_none", "value": False, "evaluated": True}


def _folder_split(path: str) -> str | None:
    parts = PurePosixPath(str(path).replace("\\", "/")).parts
    return next((part for part in parts if part in {"train", "val", "test"}), None)


def _snapshot_manifest_identity(snapshot: Path) -> tuple[str, str]:
    manifest_path = snapshot / "import_manifest.json"
    manifest = _read_json(manifest_path)
    if (manifest.get("snapshot_id") != snapshot.name
            or manifest.get("source_file_count") != 8104
            or manifest.get("copied_file_count") != 8104
            or manifest.get("source_modified") is not False):
        raise ValueError("The verified immutable legacy snapshot manifest identity changed.")
    if manifest.get("failed_file_count") != 0:
        raise ValueError("The legacy snapshot manifest records copy failures.")
    return sha256_file(manifest_path), str(manifest.get("source_root"))


def _all_payload_hashes(snapshot: Path, import_manifest: dict) -> None:
    payload = snapshot / "payload"
    records = {row["relative_path"]: row for row in import_manifest.get("records", [])}
    actual = {path.relative_to(payload).as_posix(): path
              for path in payload.rglob("*") if path.is_file()}
    if len(actual) != 8104 or len(records) != 8104 or set(actual) != set(records):
        raise ValueError("The verified snapshot payload file inventory changed.")
    for relative, path in actual.items():
        row = records[relative]
        if (path.stat().st_size != int(row["bytes"])
                or sha256_file(path).casefold() != str(row["sha256"]).casefold()):
            raise ValueError(f"Snapshot payload failed immutable manifest verification: {relative}")


def _target_heads(target_registry: dict) -> dict[str, dict]:
    heads = target_registry.get("output_heads", {})
    if set(heads) != set(HEADS):
        raise ValueError("The canonical shared CNN target registry must define exactly five heads.")
    return heads


def _media_record(record: dict, payload: Path, *, source_rel: str | None,
                  media_hash: str | None, media_role: str,
                  source_group_hash: str | None, source_group_status: str,
                  historical_split: str | None, proposed_split: str | None,
                  source_taxonomy: dict, candidate_label: str | None,
                  mapping_state: str, mapping_reason: str | None = None,
                  fullbody_state: str | None = None,
                  body_images_mask: dict | None = None) -> dict:
    source_relative = _relative_snapshot_path(source_rel) if source_rel else None
    media_path = payload / source_relative if source_relative else None
    media_present = bool(media_path and media_path.is_file())
    sample_identity = {
        "source_path": source_rel,
        "media_sha256": media_hash,
        "role": media_role,
        "task": record.get("task"),
        "label": candidate_label,
        "source_class_id": record.get("original_yolo_class_id", record.get("original_class_id")),
        "source_class_name": record.get("original_yolo_class_name", record.get("original_class_name")),
        "line": record.get("annotation_line"),
    }
    sample_id = hashlib.sha256(canonical_json(sample_identity)).hexdigest()
    state = "pending" if candidate_label or mapping_state in {"unmapped", "human_required"} else "missing"
    if not media_present:
        state = "invalid"
    item = {
        "sample_id": sample_id,
        "sample_kind": media_role,
        "source_path": source_rel,
        "media_sha256": media_hash,
        "media_bytes": media_path.stat().st_size if media_present else None,
        "media_present": media_present,
        "source_taxonomy": source_taxonomy,
        "source_class_id": record.get("original_yolo_class_id", record.get("original_class_id")),
        "source_class_name": record.get("original_yolo_class_name", record.get("original_class_name")),
        "source_label_candidate": candidate_label,
        "mapping_state": mapping_state,
        "mapping_reason": mapping_reason,
        "fullbody_state": fullbody_state,
        "body_images_target_mask": body_images_mask,
        "location_metadata": {
            "source_location": {"state": "missing", "value": None},
            "crop_override": {"state": "missing", "value": None},
            "effective_location": {"state": "missing", "value": None},
            "reason": "location metadata is not present in the immutable snapshot manifest",
        },
        "historical_split": historical_split,
        "migration_proposed_split": proposed_split,
        "source_sha256": source_group_hash,
        "source_group_id": (f"sha256:{source_group_hash}" if source_group_hash else None),
        "source_group_status": source_group_status,
        "label_state": state,
        "human_confirmed": False,
        "training_eligible": False,
        "eligibility_reasons": [
            "legacy_data_not_human_confirmed",
            "training_readiness_not_established",
        ],
    }
    if media_present:
        item["media_relative_path"] = f"media/{media_hash}{media_path.suffix.lower()}"
    return item


def _write_dataset(destination_parent: Path, dataset_id: str, kind: str,
                   model: dict, source_identity: dict, target_identity: dict,
                   records: list[dict], media_sources: dict[str, Path],
                   source_groups: dict, extra_files: dict[str, bytes],
                   validation: dict) -> dict:
    version, fingerprint = _dataset_version(
        dataset_id, source_identity, records, target_identity,
        {
            "source_groups": source_groups,
            "validation": validation,
            "extra_files_sha256": {
                name: hashlib.sha256(data).hexdigest()
                for name, data in sorted(extra_files.items())
            },
        },
    )
    final = destination_parent / dataset_id / version
    if final.exists():
        existing = _read_json(final / "dataset_manifest.json")
        if existing.get("content_fingerprint") != fingerprint:
            raise ValueError(f"Refusing to overwrite an existing canonical version: {final}")
        verify_canonical_dataset(final)
        _mark_superseded_versions(destination_parent / dataset_id, version, fingerprint)
        return {"dataset_id": dataset_id, "version": version, "path": str(final),
                "duplicate": True, **existing["inventory"]}

    destination_parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{dataset_id}_", dir=destination_parent))
    try:
        image_paths = set()
        for record in records:
            relative = record.get("media_relative_path")
            if relative:
                image_paths.add(relative)
            source_media = record.get("source_media_relative_path")
            if source_media:
                image_paths.add(source_media)
        for relative in sorted(image_paths):
            source = media_sources[relative]
            expected = Path(relative).name.split(".", 1)[0]
            _copy_verified(source, staging / relative, expected)
        for relative, data in extra_files.items():
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if records:
            (staging / "records.jsonl").write_bytes(
                b"".join(canonical_json(row) for row in records))
        (staging / "source_groups.json").write_bytes(canonical_json(source_groups))
        (staging / "validation_summary.json").write_bytes(canonical_json(validation))
        files = {}
        for path in sorted(p for p in staging.rglob("*") if p.is_file()):
            relative = path.relative_to(staging).as_posix()
            files[relative] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
        hashes_payload = {"schema_version": 1, "files": files}
        (staging / "hashes.json").write_bytes(canonical_json(hashes_payload))
        inventory = {
            "sample_count": len(records),
            "media_count": len(image_paths),
            "eligible_count": sum(bool(row.get("training_eligible")) for row in records),
            "pending_count": sum(row.get("label_state") == "pending" for row in records),
            "missing_count": sum(row.get("label_state") == "missing" for row in records),
            "invalid_count": sum(row.get("label_state") == "invalid" for row in records),
            "unresolved_count": sum(row.get("mapping_state") in {"unmapped", "human_required"}
                                    for row in records),
            "source_group_count": len(source_groups.get("verified_groups", [])),
            "unknown_source_group_count": int(source_groups.get("unknown_sample_count", 0)),
        }
        manifest = {
            "schema_version": 1,
            "format": "newassetapp.canonical-training-source",
            "status": "active",
            "kind": kind,
            "dataset_id": dataset_id,
            "version": version,
            "content_fingerprint": fingerprint,
            "model": model,
            "source_identity": source_identity,
            "target_identity": target_identity,
            "inventory": inventory,
            "training_ready": False,
            "training_blockers": validation.get("training_blockers", []),
            "files": files,
            "hashes_sha256": sha256_file(staging / "hashes.json"),
        }
        (staging / "dataset_manifest.json").write_bytes(canonical_json(manifest))
        destination_parent.mkdir(parents=True, exist_ok=True)
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, final)
        _mark_superseded_versions(destination_parent / dataset_id, version, fingerprint)
        return {"dataset_id": dataset_id, "version": version, "path": str(final),
                "duplicate": False, **inventory}
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def _mark_superseded_versions(dataset_root: Path, active_version: str,
                              active_fingerprint: str) -> None:
    if not dataset_root.is_dir():
        return
    for version_dir in dataset_root.iterdir():
        if not version_dir.is_dir() or version_dir.name == active_version:
            continue
        manifest_path = version_dir / "dataset_manifest.json"
        if not manifest_path.is_file():
            continue
        manifest = _read_json(manifest_path)
        if manifest.get("content_fingerprint") == active_fingerprint:
            raise ValueError(f"Canonical content fingerprint appears under two versions: {version_dir}")
        if (manifest.get("status") == "superseded"
                and manifest.get("superseded_by") == active_version):
            continue
        manifest["status"] = "superseded"
        manifest["superseded_by"] = active_version
        staging = manifest_path.with_suffix(".json.tmp")
        staging.write_bytes(canonical_json(manifest))
        os.replace(staging, manifest_path)


def verify_canonical_dataset(dataset_dir: Path) -> dict:
    manifest_path = dataset_dir / "dataset_manifest.json"
    hashes_path = dataset_dir / "hashes.json"
    if not manifest_path.is_file() or not hashes_path.is_file():
        raise ValueError(f"Canonical dataset manifest is incomplete: {dataset_dir}")
    manifest, hashes = _read_json(manifest_path), _read_json(hashes_path)
    if sha256_file(hashes_path).casefold() != str(manifest.get("hashes_sha256", "")).casefold():
        raise ValueError(f"Canonical hashes.json checksum mismatch: {dataset_dir}")
    if hashes.get("files") != manifest.get("files"):
        raise ValueError(f"Canonical dataset hash catalogs differ: {dataset_dir}")
    expected = set(manifest["files"]) | {"hashes.json", "dataset_manifest.json"}
    actual = {p.relative_to(dataset_dir).as_posix()
              for p in dataset_dir.rglob("*") if p.is_file()}
    if actual != expected:
        raise ValueError(f"Canonical dataset file inventory mismatch: {dataset_dir}")
    for relative, identity in manifest["files"].items():
        path = dataset_dir / relative
        if (not path.is_file() or path.is_symlink()
                or path.stat().st_size != int(identity["bytes"])
                or sha256_file(path).casefold() != str(identity["sha256"]).casefold()):
            raise ValueError(f"Canonical dataset payload hash mismatch: {relative}")
    return manifest


def _head_sources(payload: Path, shared_manifest: dict) -> dict[str, list[dict]]:
    heads = {head: [] for head in HEADS}
    source_taxonomy_asset = {
        "registry_id": "legacy_asset_classifier_26class",
        "version": "checkpoint_sha256:EB1251DADE9293098E327F3E708BF92F0C5FC09C272C6CDDB0F4F04F210AE6D2",
    }
    source_taxonomy_yolo = {
        "registry_id": LEGACY_YOLO_REGISTRY,
        "version": "best.pt:57449664AA24427C703770AE155A361DA252F26BE4840242AAE95F3017DF58EA",
    }
    copies = shared_manifest.get("copies", [])
    for row in copies:
        source_class = str(row.get("original_class_name") or "")
        head = "portrait" if source_class in {"bodypart_portrait_clothed", "bodypart_portrait_topless"} else "body_images"
        candidate = {"bodypart_portrait_clothed": "portrait",
                     "bodypart_portrait_topless": "tportrait"}.get(source_class)
        mapping_state = "explicit_source_candidate_requires_review" if candidate else "unmapped"
        mapped = dict(row)
        mapped["task"] = "body_images" if head == "body_images" else "portrait"
        mapped["original_class_id"] = row.get("original_class_id")
        mapped["original_class_name"] = source_class
        item = _media_record(
            mapped, payload, source_rel=row.get("destination_relative_path"),
            media_hash=row.get("source_sha256"), media_role="legacy_folder_copy",
            source_group_hash=row.get("source_sha256"),
            source_group_status="verified_exact_image_hash",
            historical_split=row.get("legacy_split"), proposed_split=row.get("proposed_split"),
            source_taxonomy=source_taxonomy_asset,
            candidate_label=candidate or row.get("label_candidate"),
            mapping_state=mapping_state,
            mapping_reason=("legacy portrait class candidate; human confirmation required"
                            if candidate else "legacy body-region label has no approved Cum/Accessory target"),
            body_images_mask={
                "cum": _body_images_target_state(None),
                "accessory": _body_images_target_state(None),
            } if head == "body_images" else None,
        )
        item["source_relative_path"] = row.get("source_relative_path")
        item["source_class_id"] = row.get("original_class_id")
        item["source_class_name"] = source_class
        heads[head].append(item)

    for row in shared_manifest.get("crops", []):
        source_class = str(row.get("original_yolo_class_name") or "")
        head = str(row.get("task"))
        if head not in {"body_images", "fullbody_state"}:
            continue
        head_name = "fullbody" if head == "fullbody_state" else "body_images"
        candidate = row.get("label_candidate")
        state = candidate if candidate in {"topless", "bottomless"} else None
        mapping_state = ("legacy_state_candidate_requires_review" if state else
                         "unmapped" if candidate else "missing")
        item = _media_record(
            row, payload, source_rel=row.get("crop_path"),
            media_hash=row.get("crop_sha256"), media_role="yolo_derived_crop",
            source_group_hash=row.get("source_sha256"),
            source_group_status="verified_exact_parent_image_hash",
            historical_split=row.get("source_dataset_split"),
            proposed_split=row.get("stable_proposed_split"),
            source_taxonomy=source_taxonomy_yolo,
            candidate_label=candidate,
            mapping_state=mapping_state,
            mapping_reason=("legacy Fullbody state candidate; human confirmation required"
                            if state else
                            "legacy YOLO region/class is not an approved CNN target"
                            if candidate else "source has no head-specific class label"),
            fullbody_state=state,
            body_images_mask={
                "cum": _body_images_target_state(None),
                "accessory": _body_images_target_state(None),
            } if head_name == "body_images" else None,
        )
        item["original_yolo_class_id"] = row.get("original_yolo_class_id")
        item["original_yolo_class_name"] = source_class
        item["source_label_path"] = row.get("source_label_path")
        item["source_bbox_normalized_xywh"] = row.get("bbox_normalized_xywh")
        item["crop_bbox_source_xyxy"] = row.get("crop_bbox_source_xyxy")
        heads[head_name].append(item)

    for row in shared_manifest.get("review_only_legacy_examples", []):
        original_class = str(row.get("original_class_name") or "")
        item = _media_record(
            row, payload, source_rel=row.get("destination_relative_path"),
            media_hash=row.get("source_sha256"), media_role="legacy_fullbody_group",
            source_group_hash=row.get("source_sha256"),
            source_group_status="verified_exact_image_hash",
            historical_split=_folder_split(str(row.get("source_relative_path"))),
            proposed_split=None,
            source_taxonomy=source_taxonomy_asset,
            candidate_label=None, mapping_state="unmapped",
            mapping_reason=f"broad legacy group {original_class!r} has no approved state mapping",
        )
        item["source_relative_path"] = row.get("source_relative_path")
        item["source_class_id"] = row.get("original_class_id")
        item["source_class_name"] = original_class
        item["state_mapping"] = row.get("state_mapping")
        heads["fullbody"].append(item)

    active_root = payload / "unified_body_images_fullbody"
    active_observations = []
    for split in ("train", "val", "test"):
        split_root = active_root / split
        if not split_root.is_dir():
            continue
        for path in sorted(p for p in split_root.rglob("*")
                           if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES):
            rel = path.relative_to(payload).as_posix()
            folder_parts = path.relative_to(split_root).parts
            head_folder = folder_parts[0] if folder_parts else ""
            class_folder = folder_parts[1] if len(folder_parts) > 1 else None
            active_observations.append({
                "path": rel,
                "sha256": sha256_file(path),
                "historical_split": split,
                "folder_head_candidate": head_folder,
                "folder_label_candidate": class_folder,
                "source_group_status": "exact_content_hash_match_only",
                "training_eligible": False,
                "note": "active split path has no sample-level confirmation record",
            })
    records_by_hash = defaultdict(list)
    for head, rows in heads.items():
        for row in rows:
            if row.get("media_sha256"):
                records_by_hash[row["media_sha256"]].append((head, row))
    for observation in active_observations:
        matches = records_by_hash.get(observation["sha256"], [])
        if matches:
            observation["matched_sample_ids"] = sorted(row["sample_id"] for _, row in matches)
            observation["match_count"] = len(matches)
            observation["label_relation"] = "content-identical-to-review-manifest-media"
        else:
            head = ("fullbody" if observation["folder_head_candidate"] == "fullbody_state"
                    else "body_images")
            observation["matched_sample_ids"] = []
            observation["match_count"] = 0
            observation["label_relation"] = "no content match in review manifest"
            row = _media_record(
                {"task": head}, payload, source_rel=observation["path"],
                media_hash=observation["sha256"], media_role="unmatched_active_split_path",
                source_group_hash=None, source_group_status="unknown",
                historical_split=observation["historical_split"], proposed_split=None,
                source_taxonomy={"registry_id": "legacy_unmanifested_active_split",
                                 "version": None},
                candidate_label=observation["folder_label_candidate"],
                mapping_state="unmapped",
                mapping_reason="active split path has no review-manifest content match",
                body_images_mask={
                    "cum": _body_images_target_state(None),
                    "accessory": _body_images_target_state(None),
                } if head == "body_images" else None,
            )
            row["folder_label_candidate"] = observation["folder_label_candidate"]
            heads[head].append(row)
    for head in HEADS:
        heads[head] = sorted(heads[head], key=lambda row: row["sample_id"])
        heads[head + "_active_split_observations"] = [
            row for row in active_observations
            if row["folder_head_candidate"] == (
                "fullbody_state" if head == "fullbody" else "body_images")
        ] if head in {"fullbody", "body_images"} else []
    return heads


def _source_groups(records: list[dict]) -> dict:
    groups = defaultdict(list)
    unknown = 0
    for row in records:
        group_id = row.get("source_group_id")
        if group_id:
            groups[group_id].append(row["sample_id"])
        else:
            unknown += 1
    return {
        "schema_version": 1,
        "grouping_policy": "exact verified source SHA256 only; no filename-family inference",
        "verified_groups": [{"source_group_id": group_id,
                             "sample_ids": sorted(sample_ids)}
                            for group_id, sample_ids in sorted(groups.items())],
        "unknown_sample_count": unknown,
        "unknown_sample_ids": sorted(row["sample_id"] for row in records
                                     if not row.get("source_group_id")),
    }


def _validation(records: list[dict], *, missing_source_count: int = 0,
                extra_blockers: list[str] | None = None) -> dict:
    blockers = [
        "legacy labels are not human-confirmed",
        "verified source-family grouping is incomplete",
        "training readiness has not been established",
    ]
    if not any(row.get("training_eligible") for row in records):
        blockers.append("no currently eligible samples")
    if missing_source_count:
        blockers.append(f"{missing_source_count} manifest rows have missing media")
    blockers.extend(extra_blockers or [])
    return {
        "schema_version": 1,
        "inventory_complete": True,
        "training_ready": False,
        "training_blockers": blockers,
        "sample_count": len(records),
        "eligible_count": sum(bool(row.get("training_eligible")) for row in records),
        "pending_count": sum(row.get("label_state") == "pending" for row in records),
        "missing_count": sum(row.get("label_state") == "missing" for row in records),
        "invalid_count": sum(row.get("label_state") == "invalid" for row in records),
        "unresolved_count": sum(row.get("mapping_state") in {"unmapped", "human_required"}
                                for row in records),
        "missing_media_count": missing_source_count,
    }


def _normalize_cnn(payload: Path, canonical_root: Path, snapshot_id: str,
                   snapshot_manifest_sha256: str, shared_manifest_sha256: str,
                   target_registry: dict) -> list[dict]:
    shared = _read_json(payload / "unified_body_images_fullbody" / "manifests" / "migration_manifest.json")
    heads = _head_sources(payload, shared)
    registry = _head_targets(target_registry)
    source_identity = {
        "normalizer_id": NORMALIZER_ID,
        "normalizer_version": NORMALIZER_VERSION,
        "snapshot_id": snapshot_id,
        "snapshot_manifest_sha256": snapshot_manifest_sha256,
        "source_manifest_sha256": shared_manifest_sha256,
        "source_registry_id": "legacy_shared_cnn_migration_manifest",
        "source_registry_version": "legacy_asset_classifier_26class_and_yolo_32class",
    }
    out = []
    for head in HEADS:
        records = sorted(heads[head], key=lambda row: row["sample_id"])
        source_groups = _source_groups(records)
        missing = sum(not row["media_present"] for row in records)
        validation = _validation(
            records, missing_source_count=missing,
            extra_blockers=(["head taxonomy or sample inventory is empty"] if not records else []),
        )
        model = {"id": SHARED_MODEL_ID, "version": SHARED_MODEL_VERSION,
                 "head_id": head, "shared_model_id": SHARED_MODEL_ID}
        target_identity = {
            "registry_id": SHARED_REGISTRY_ID,
            "registry_version": SHARED_REGISTRY_VERSION,
            "registry_sha256": hashlib.sha256(canonical_json(target_registry)).hexdigest(),
            "head_id": head,
            "head_classes": registry[head],
        }
        media_sources = {}
        for row in records:
            relative = row.get("media_relative_path")
            if relative and row.get("media_present"):
                media_sources[relative] = payload / _relative_snapshot_path(row["source_path"])
        # Parent-source media is copied only when it is present in the immutable snapshot.
        source_hash_paths = {}
        for row in records:
            if row.get("source_sha256"):
                source_hash_paths.setdefault(row["source_sha256"], None)
        if source_hash_paths:
            yolo_images = [p for p in (payload / "yolo" / "images").rglob("*")
                           if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES]
            by_hash = defaultdict(list)
            for path in yolo_images:
                by_hash[sha256_file(path)].append(path)
            for digest in source_hash_paths:
                matches = by_hash.get(digest, [])
                if len(matches) == 1:
                    relative = f"sources/{digest}{matches[0].suffix.lower()}"
                    source_hash_paths[digest] = relative
                    media_sources[relative] = matches[0]
            for row in records:
                digest = row.get("source_sha256")
                if digest and source_hash_paths.get(digest):
                    row["source_media_relative_path"] = source_hash_paths[digest]
                elif digest:
                    row["source_group_status"] = "hash_recorded_parent_media_not_found"
        destination_parent = canonical_root / "cnn" / head / "datasets"
        extra_files = {}
        observations = heads.get(head + "_active_split_observations", [])
        if observations:
            extra_files["active_split_observations.json"] = canonical_json(observations)
        out.append(_write_dataset(
            destination_parent, f"legacy_shared_cnn_{head}", "cnn_head",
            model, source_identity, target_identity, records, media_sources,
            source_groups, extra_files, validation,
        ))
    return out


def _head_targets(registry: dict) -> dict[str, list[dict]]:
    heads = registry.get("output_heads", {})
    return {head: list(heads[head].get("classes", [])) for head in HEADS}


def _normalize_clothing(payload: Path, canonical_root: Path, snapshot_id: str,
                        snapshot_manifest_sha256: str, target_registry: dict) -> dict:
    base = payload / "clothing_classifier"
    split_manifest = _read_json(base / "manifests" / "phase5b_split_manifest.json")
    registry = _read_json(base / "classes" / "registry.json")
    records, media_sources = [], {}
    source_groups = {"schema_version": 1,
                     "grouping_policy": "source-family identity unavailable; no filename inference",
                     "verified_groups": [],
                     "unknown_sample_count": len(split_manifest.get("records", [])),
                     "unknown_sample_ids": []}
    for row in split_manifest.get("records", []):
        target_path = base / _relative_snapshot_path(row["target_relative_path"])
        source_path = base / _relative_snapshot_path(row["source_relative_path"])
        digest = str(row["sha256"]).lower()
        sample_id = hashlib.sha256(canonical_json({
            "relative_path": row["target_relative_path"], "sha256": digest,
            "class_name": row["class_name"], "assigned_split": row["assigned_split"],
        })).hexdigest()
        present = target_path.is_file()
        relative = f"media/{digest}{target_path.suffix.lower()}" if present else None
        records.append({
            "sample_id": sample_id,
            "media_relative_path": relative,
            "media_sha256": digest,
            "media_bytes": target_path.stat().st_size if present else None,
            "media_present": present,
            "source_path": row.get("source_relative_path"),
            "source_file_present": source_path.is_file(),
            "source_sha256": digest,
            "source_group_id": None,
            "source_group_status": "unknown_source_family",
            "historical_split": row.get("original_split"),
            "manifest_split": row.get("split"),
            "assigned_split": row.get("assigned_split"),
            "source_taxonomy": {
                "registry_id": registry.get("model_id"),
                "version": registry.get("taxonomy_version"),
                "class_count": registry.get("class_count"),
            },
            "source_class_id": next((c["class_id"] for c in registry.get("classes", [])
                                     if c["class_name"] == row["class_name"]), None),
            "source_class_name": row["class_name"],
            "target_class_candidate": row["class_name"],
            "label_state": "pending" if present else "invalid",
            "human_confirmed": False,
            "training_eligible": False,
            "eligibility_reasons": [
                "folder_label_not_independently_human_confirmed",
                "source_family_identity_unavailable",
            ],
        })
        source_groups["unknown_sample_ids"].append(sample_id)
        if present:
            media_sources[relative] = target_path
    records.sort(key=lambda row: row["sample_id"])
    source_identity = {
        "normalizer_id": NORMALIZER_ID,
        "normalizer_version": NORMALIZER_VERSION,
        "snapshot_id": snapshot_id,
        "snapshot_manifest_sha256": snapshot_manifest_sha256,
        "source_manifest_sha256": sha256_file(base / "manifests" / "phase5b_split_manifest.json"),
        "source_registry_id": registry.get("model_id"),
        "source_registry_version": registry.get("taxonomy_version"),
    }
    target_identity = {
        "registry_id": registry.get("model_id"),
        "registry_version": registry.get("taxonomy_version"),
        "registry_sha256": hashlib.sha256(canonical_json(registry)).hexdigest(),
        "class_order": registry.get("class_order"),
    }
    validation = _validation(records, missing_source_count=sum(not r["media_present"] for r in records),
                             extra_blockers=["source-family identity unavailable",
                                             "human confirmation status absent from source manifest"])
    return _write_dataset(
        canonical_root / "cnn" / "clothing_broad" / "datasets",
        "legacy_clothing_broad", "independent_cnn_model",
        {"id": registry.get("model_id"), "version": registry.get("taxonomy_version"),
         "architecture": registry.get("architecture"),
         "checkpoint_identity": registry.get("checkpoint_identity")},
        source_identity, target_identity, records, media_sources, source_groups,
        {"classes/registry.json": canonical_json(registry),
         "classes/classes.txt": (base / "classes" / "classes.txt").read_bytes()},
        validation,
    )


def _yolo_target(class_name: str, class_id: int, approved: dict[str, int]) -> dict:
    if class_name in AMBIGUOUS_YOLO:
        row = dict(AMBIGUOUS_YOLO[class_name])
        return {"source_class_id": class_id, "source_class_name": class_name,
                "target_class_id": None, "target_class_name": None,
                "mapping_type": "human_required", **row}
    if class_name in approved:
        return {"source_class_id": class_id, "source_class_name": class_name,
                "target_class_id": approved[class_name], "target_class_name": class_name,
                "mapping_type": "exact_name", "human_review_required": True}
    if class_name in APPROVED_ALIASES:
        target_id, target_name = APPROVED_ALIASES[class_name]
        return {"source_class_id": class_id, "source_class_name": class_name,
                "target_class_id": target_id, "target_class_name": target_name,
                "mapping_type": "approved_alias", "human_review_required": True}
    return {"source_class_id": class_id, "source_class_name": class_name,
            "target_class_id": None, "target_class_name": None,
            "mapping_type": "unresolved", "reason": "no approved target mapping"}


def _normalize_yolo(payload: Path, canonical_root: Path, snapshot_id: str,
                    snapshot_manifest_sha256: str, target_registry: dict) -> dict:
    legacy_classes = _read_json(payload / "yolo" / "class_registry.json")["classes"]
    shared = _read_json(payload / "unified_body_images_fullbody" / "manifests" / "migration_manifest.json")
    v1_classes = {row["name"]: int(row["id"]) for row in target_registry["classes"]}
    v1_names = {int(row["id"]): row["name"] for row in target_registry["classes"]}
    class_map = {int(row["class_id"]): str(row["class_name"]) for row in legacy_classes}
    pair_rows = shared.get("yolo_active_pairs", [])
    source_images = [p for p in (payload / "yolo" / "images").rglob("*")
                     if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES]
    images_by_hash = defaultdict(list)
    for path in source_images:
        images_by_hash[sha256_file(path)].append(path)
    annotation_images = []
    media_sources = {}
    label_outputs: dict[str, list[str]] = defaultdict(list)
    class_counts = Counter()
    mapping_counts = Counter()
    verified_source_groups = {}
    exact_hashes = set()
    for pair in pair_rows:
        image_hash = str(pair["image_sha256"]).lower()
        image_matches = images_by_hash.get(image_hash, [])
        if len(image_matches) != 1:
            raise ValueError(f"Expected exactly one snapshot image for YOLO hash {image_hash}; found {len(image_matches)}")
        source_image = image_matches[0]
        label_source = payload / _relative_snapshot_path(pair["destination_label"])
        label_hash = str(pair["label_sha256"]).lower()
        if not label_source.is_file() or sha256_file(label_source).casefold() != label_hash:
            raise ValueError(f"Legacy YOLO label hash mismatch: {pair['destination_label']}")
        split = str(pair["source_split"])
        image_relative = f"images/{split}/{image_hash}{source_image.suffix.lower()}"
        label_relative = f"labels/{split}/{image_hash}.txt"
        raw_lines = label_source.read_text(encoding="utf-8-sig").splitlines()
        annotations = []
        mapped_lines = []
        for line_number, raw in enumerate(raw_lines, 1):
            if not raw.strip():
                continue
            fields = raw.split()
            try:
                source_id = int(fields[0])
                coordinates = [float(value) for value in fields[1:]]
            except (ValueError, IndexError):
                source_id, coordinates = -1, []
            if (source_id not in class_map or len(coordinates) != 4
                    or any(not 0 <= value <= 1 for value in coordinates)
                    or coordinates[2] <= 0 or coordinates[3] <= 0):
                annotations.append({
                    "line_number": line_number, "raw_line": raw,
                    "source_class_id": source_id,
                    "source_class_name": class_map.get(source_id),
                    "target_class_id": None, "target_class_name": None,
                    "mapping_type": "invalid", "label_state": "invalid",
                    "mapping_reason": "invalid class ID or normalized xywh geometry",
                    "human_confirmed": False, "training_eligible": False,
                })
                mapping_counts["invalid"] += 1
                continue
            source_name = class_map[source_id]
            mapping = _yolo_target(source_name, source_id, v1_classes)
            state = ("pending" if mapping["mapping_type"] == "human_required"
                     else "unmapped" if mapping["mapping_type"] == "unresolved"
                     else "pending")
            annotation = {
                "line_number": line_number,
                "raw_line": raw,
                "source_class_id": source_id,
                "source_class_name": source_name,
                "source_registry_id": LEGACY_YOLO_REGISTRY,
                "source_taxonomy_version": "best.pt:32-class",
                "normalized_xywh": coordinates,
                "target_class_id": mapping.get("target_class_id"),
                "target_class_name": mapping.get("target_class_name"),
                "target_registry_id": target_registry["registry_id"],
                "target_registry_version": str(target_registry["schema_version"]),
                "target_options": mapping.get("target_options", []),
                "mapping_type": mapping["mapping_type"],
                "mapping_reason": mapping.get("reason"),
                "fullbody_state": mapping.get("fullbody_state"),
                "label_state": state,
                "human_confirmed": False,
                "training_eligible": False,
            }
            annotations.append(annotation)
            mapping_counts[mapping["mapping_type"]] += 1
            if mapping.get("target_class_id") is not None:
                target_id = int(mapping["target_class_id"])
                class_counts[target_id] += 1
                cx, cy, width, height = coordinates
                mapped_lines.append(
                    f"{target_id} {cx:.6f} {cy:.6f} {width:.6f} {height:.6f}")
            exact_hashes.add(image_hash)
        label_outputs[label_relative].extend(mapped_lines)
        annotation_images.append({
            "sample_id": hashlib.sha256(canonical_json({
                "image_sha256": image_hash, "label_sha256": label_hash,
                "source_split": split,
            })).hexdigest(),
            "image_relative_path": image_relative,
            "label_relative_path": label_relative,
            "image_sha256": image_hash,
            "label_sha256": label_hash,
            "image_bytes": source_image.stat().st_size,
            "source_path": pair.get("source_image"),
            "source_label_path": pair.get("source_label"),
            "historical_split": split,
            "source_group_id": None,
            "source_group_status": "unknown",
            "location_metadata": {
                "source_location": {"state": "missing", "value": None},
                "crop_override": {"state": "missing", "value": None},
                "effective_location": {"state": "missing", "value": None},
            },
            "annotations": annotations,
            "human_confirmed": False,
            "training_eligible": False,
            "eligibility_reasons": [
                "legacy_annotation_semantic_review_pending",
                "source_group_identity_unverified",
            ],
        })
        media_sources[image_relative] = source_image
    paired_image_hashes = {str(row["image_sha256"]).lower() for row in pair_rows}
    unmatched_images = []
    for source_image in source_images:
        image_hash = sha256_file(source_image)
        if image_hash in paired_image_hashes:
            continue
        relative_source = source_image.relative_to(payload / "yolo").as_posix()
        split = _folder_split(relative_source) or "unknown"
        image_relative = f"images/{split}/{image_hash}{source_image.suffix.lower()}"
        unmatched_images.append({
            "sample_id": hashlib.sha256(canonical_json({
                "image_sha256": image_hash, "source_path": relative_source,
                "label_state": "missing",
            })).hexdigest(),
            "image_relative_path": image_relative,
            "image_sha256": image_hash,
            "source_path": relative_source,
            "historical_split": split,
            "source_group_id": None,
            "source_group_status": "unknown",
            "location_metadata": {
                "source_location": {"state": "missing", "value": None},
                "crop_override": {"state": "missing", "value": None},
                "effective_location": {"state": "missing", "value": None},
            },
            "annotations": [],
            "label_state": "missing",
            "human_confirmed": False,
            "training_eligible": False,
            "eligibility_reasons": ["no matching legacy label pair in snapshot manifest"],
        })
        media_sources[image_relative] = source_image
    quarantined_rows = shared.get("excluded_from_active_yolo", [])
    quarantined = []
    for row in quarantined_rows:
        source_image = payload / _relative_snapshot_path(row["copied_image"])
        source_label = payload / _relative_snapshot_path(row["copied_label"])
        image_hash = str(row["image_sha256"]).lower()
        label_hash = str(row["label_sha256"]).lower()
        image_present = source_image.is_file() and sha256_file(source_image).casefold() == image_hash
        label_present = source_label.is_file() and sha256_file(source_label).casefold() == label_hash
        quarantined.append({
            "source_path": row.get("source_image"),
            "source_label_path": row.get("source_label"),
            "image_sha256": image_hash, "label_sha256": label_hash,
            "media_present": image_present and label_present,
            "historical_split": row.get("source_split"),
            "invalid_lines": row.get("invalid_lines", []),
            "label_state": "invalid",
            "human_confirmed": False, "training_eligible": False,
            "reason": "invalid legacy annotation; preserved in quarantine inventory",
        })
        mapping_counts["quarantined_image_pair"] += 1
        if image_present:
            relative = f"review_required/images/{image_hash}{source_image.suffix.lower()}"
            media_sources[relative] = source_image
            quarantined[-1]["image_relative_path"] = relative
        if label_present:
            relative = f"review_required/labels/{label_hash}.txt"
            media_sources[relative] = source_label
            quarantined[-1]["label_relative_path"] = relative
    all_samples = annotation_images + unmatched_images
    split_groups = {"schema_version": 1,
                    "grouping_policy": "unknown; exact source hash identifies image bytes only",
                    "verified_groups": [],
                    "unknown_sample_count": len(all_samples),
                    "unknown_sample_ids": sorted(row["sample_id"] for row in all_samples)}
    validation = {
        "schema_version": 1,
        "inventory_complete": True,
        "training_ready": False,
        "training_blockers": [
            "legacy YOLO labels require human semantic review",
            "Outdoor and Swim samples require explicit human target selection",
            "action_event and location_bed remain unresolved",
            "topless and bottomless require reviewed broad detector target and state metadata",
            "one invalid legacy pair is quarantined",
            "source-group identity is unverified",
            "legacy source contains no test split",
            f"{len(unmatched_images)} snapshot images have no verified label pair",
            "human confirmation is absent",
        ],
        "image_count": len(annotation_images) + len(unmatched_images),
        "unmatched_image_count": len(unmatched_images),
        "annotation_count": sum(len(row["annotations"]) for row in annotation_images),
        "mapped_annotation_count": sum(count for key, count in mapping_counts.items()
                                       if key in {"exact_name", "approved_alias"}),
        "human_required_annotation_count": mapping_counts["human_required"],
        "unresolved_annotation_count": mapping_counts["unresolved"],
        "invalid_annotation_count": mapping_counts["invalid"],
        "quarantined_image_pair_count": len(quarantined),
        "historical_split_counts": dict(Counter(row["historical_split"] for row in annotation_images)),
        "verified_source_group_count": 0,
        "unknown_source_group_count": len(all_samples),
        "class_counts_by_target_id": {str(key): value for key, value in sorted(class_counts.items())},
    }
    target_identity = {
        "registry_id": target_registry["registry_id"],
        "registry_version": str(target_registry["schema_version"]),
        "registry_sha256": hashlib.sha256(canonical_json(target_registry)).hexdigest(),
        "class_count": len(v1_classes),
    }
    source_identity = {
        "normalizer_id": NORMALIZER_ID,
        "normalizer_version": NORMALIZER_VERSION,
        "snapshot_id": snapshot_id,
        "snapshot_manifest_sha256": snapshot_manifest_sha256,
        "source_manifest_sha256": sha256_file(payload / "yolo" / "manifests" / "migration_manifest.json"),
        "source_registry_id": LEGACY_YOLO_REGISTRY,
        "source_registry_version": "best.pt:32-class",
        "checkpoint_sha256": "57449664AA24427C703770AE155A361DA252F26BE4840242AAE95F3017DF58EA",
    }
    dataset_id = "legacy_yolo_detector_v1"
    records_for_fingerprint = sorted(all_samples, key=lambda row: row["sample_id"])
    all_records = records_for_fingerprint + sorted(quarantined, key=lambda row: row["image_sha256"])
    version, fingerprint = _dataset_version(
        dataset_id, source_identity, all_records, target_identity,
        {
            "source_groups": split_groups,
            "validation": validation,
            "class_mappings": [
                _yolo_target(name, source_id, v1_classes)
                for source_id, name in sorted(class_map.items())
            ],
            "label_outputs": {
                name: lines for name, lines in sorted(label_outputs.items())
            },
        },
    )
    destination_parent = canonical_root / "yolo" / "datasets"
    final = destination_parent / dataset_id / version
    if final.exists():
        existing = verify_canonical_dataset(final)
        if existing.get("content_fingerprint") != fingerprint:
            raise ValueError(f"Refusing to overwrite an existing YOLO version: {final}")
        _mark_superseded_versions(stage_parent, version, fingerprint)
        return {"dataset_id": dataset_id, "version": version, "path": str(final),
                "duplicate": True, **existing["inventory"]}
    stage_parent = destination_parent / dataset_id
    stage_parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".yolo_", dir=stage_parent))
    try:
        (staging / "annotation_manifest.json").write_bytes(canonical_json({
            "schema_version": 1,
            "dataset_id": dataset_id,
            "version": version,
            "source_identity": source_identity,
            "target_identity": target_identity,
            "class_mappings": [
                _yolo_target(name, source_id, v1_classes)
                for source_id, name in sorted(class_map.items())
            ],
            "samples": sorted(annotation_images, key=lambda row: row["sample_id"]),
            "unmatched_images": sorted(unmatched_images, key=lambda row: row["sample_id"]),
            "quarantined_samples": sorted(quarantined, key=lambda row: row["image_sha256"]),
        }))
        (staging / "source_groups.json").write_bytes(canonical_json(split_groups))
        (staging / "classes.txt").write_text(
            "".join(v1_names[index] + "\n" for index in range(len(v1_names))),
            encoding="utf-8",
        )
        for split in ("train", "val", "test"):
            (staging / "images" / split).mkdir(parents=True, exist_ok=True)
            (staging / "labels" / split).mkdir(parents=True, exist_ok=True)
        yaml = ["path: .", "train: images/train", "val: images/val", "test: images/test",
                f"nc: {len(v1_names)}", "names:"]
        yaml.extend(f"  {index}: {v1_names[index]}" for index in range(len(v1_names)))
        (staging / "dataset.yaml").write_text("\n".join(yaml) + "\n", encoding="utf-8")
        for relative, source in sorted(media_sources.items()):
            # Media copies use content hashes as names; source hash is checked before copying.
            if relative.startswith("images/"):
                expected_hash = Path(relative).name.split(".", 1)[0]
            elif relative.startswith("review_required/images/"):
                expected_hash = Path(relative).name.split(".", 1)[0]
            elif relative.startswith("review_required/labels/"):
                expected_hash = Path(relative).stem
            else:
                expected_hash = sha256_file(source)
            _copy_verified(source, staging / relative, expected_hash)
        for relative, lines in sorted(label_outputs.items()):
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        sample_count = len(annotation_images)
        inventory = {
            "sample_count": sample_count + len(unmatched_images),
            "mapped_pair_count": sample_count,
            "unmatched_image_count": len(unmatched_images),
            "missing_count": len(unmatched_images),
            "media_count": len(annotation_images) + len(unmatched_images) + sum(
                "image_relative_path" in row for row in quarantined),
            "eligible_count": 0,
            "pending_count": sum(
                annotation["label_state"] == "pending"
                for row in annotation_images for annotation in row["annotations"]),
            "unresolved_count": sum(
                annotation["label_state"] == "unmapped"
                for row in annotation_images for annotation in row["annotations"]),
            "invalid_count": sum(
                annotation["label_state"] == "invalid"
                for row in annotation_images for annotation in row["annotations"]),
            "source_group_count": 0,
            "unknown_source_group_count": len(all_samples),
        }
        files = {}
        for path in sorted(p for p in staging.rglob("*") if p.is_file()):
            relative = path.relative_to(staging).as_posix()
            files[relative] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
        hashes_payload = {"schema_version": 1, "files": files}
        (staging / "hashes.json").write_bytes(canonical_json(hashes_payload))
        dataset_manifest = {
            "schema_version": 1,
            "format": "newassetapp.canonical-training-source",
            "status": "active",
            "kind": "yolo_detector",
            "dataset_id": dataset_id,
            "version": version,
            "content_fingerprint": fingerprint,
            "model": {"id": "yolo_detector", "version": "legacy-mapped-to-v1"},
            "source_identity": source_identity,
            "target_identity": target_identity,
            "inventory": inventory,
            "training_ready": False,
            "training_blockers": validation["training_blockers"],
            "files": files,
            "hashes_sha256": sha256_file(staging / "hashes.json"),
            "validation_summary": validation,
        }
        (staging / "dataset_manifest.json").write_bytes(canonical_json(dataset_manifest))
        os.replace(staging, final)
        _mark_superseded_versions(stage_parent, version, fingerprint)
        return {"dataset_id": dataset_id, "version": version, "path": str(final),
                "duplicate": False, **inventory}
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def normalize_snapshot(snapshot: Path, canonical_root: Path,
                       target_registry_path: Path,
                       yolo_registry_path: Path) -> dict:
    snapshot = snapshot.resolve()
    payload = snapshot / "payload"
    snapshot_manifest = _read_json(snapshot / "import_manifest.json")
    manifest_digest, source_root = _snapshot_manifest_identity(snapshot)
    _all_payload_hashes(snapshot, snapshot_manifest)
    target_registry = _read_json(target_registry_path)
    yolo_registry = _read_json(yolo_registry_path)
    shared_hash = sha256_file(payload / "unified_body_images_fullbody" / "manifests" /
                              "migration_manifest.json")
    cnn = _normalize_cnn(payload, canonical_root, snapshot.name,
                         manifest_digest, shared_hash, target_registry)
    clothing = _normalize_clothing(payload, canonical_root, snapshot.name,
                                   manifest_digest, target_registry)
    yolo = _normalize_yolo(payload, canonical_root, snapshot.name,
                           manifest_digest, yolo_registry)
    return {
        "snapshot_id": snapshot.name,
        "snapshot_manifest_sha256": manifest_digest,
        "source_root": source_root,
        "canonical_root": str(canonical_root.resolve()),
        "cnn_datasets": cnn,
        "independent_cnn_datasets": [clothing],
        "yolo_datasets": [yolo],
        "clothing_detailed": {
            "present": False,
            "reason": "No separate detailed-clothing dataset, registry, or manifest exists in this snapshot.",
        },
        "training_started": False,
    }


def main() -> int:
    target_registry_path = ROOT / "data" / "models" / "unified_body_images_fullbody" / "class_registry.json"
    yolo_registry_path = ROOT / "TrainingDatasetStudio" / "registries" / "yolo_detector_v1.json"
    result = normalize_snapshot(SNAPSHOT, CANONICAL_ROOT, target_registry_path,
                                yolo_registry_path)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
