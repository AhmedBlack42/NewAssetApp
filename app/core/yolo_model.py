from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from app.core.yolo_registry import YOLO_REGISTRY_PATH, approved_yolo_classes


APP_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_YOLO_CHECKPOINT = APP_ROOT / "models" / "yolo" / "best.pt"
ACTIVE_YOLO_METADATA = APP_ROOT / "data" / "models" / "active_yolo.json"
LEGACY_SUGGESTION_CHECKPOINT_SHA256 = (
    "57449664AA24427C703770AE155A361DA252F26BE4840242AAE95F3017DF58EA"
)
LEGACY_SUGGESTION_CLASS_NAMES = (
    "person", "face", "portrait_frame", "boobs", "ass", "pussy", "legs",
    "action_event", "pussy_cover_item", "ass_cover_item", "boobs_cover_item",
    "leg_cover_item", "location_home", "location_class", "location_office",
    "location_bathroom", "location_bar", "location_outdoor", "location_bed",
    "fullbody_shower", "fullbody_maid", "fullbody_nurse", "fullbody_uniform",
    "fullbody_athletic", "fullbody_swim", "fullbody_lingerie", "fullbody_work",
    "fullbody_casual", "accessory_footwear", "fullbody_topless",
    "fullbody_bottomless", "fullbody_bare",
)


class YoloPreflightError(ValueError):
    """Raised before inference when a detector is not safe for active use."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_class_names(raw_names) -> tuple[dict[int, str], list[str]]:
    if isinstance(raw_names, Mapping):
        pairs = list(raw_names.items())
    elif isinstance(raw_names, Sequence) and not isinstance(raw_names, (str, bytes)):
        pairs = list(enumerate(raw_names))
    else:
        raise ValueError("Embedded YOLO class names are not an ID-to-name mapping.")

    names: dict[int, str] = {}
    for raw_id, raw_name in pairs:
        if isinstance(raw_id, bool):
            raise ValueError("Embedded YOLO class IDs contain a malformed identity.")
        if isinstance(raw_id, int):
            class_id = int(raw_id)
        elif isinstance(raw_id, str) and raw_id.strip().isdigit():
            class_id = int(raw_id.strip())
        else:
            raise ValueError("Embedded YOLO class IDs contain a malformed identity.")
        if class_id in names or not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("Embedded YOLO class IDs/names contain duplicate or malformed identities.")
        names[class_id] = raw_name
    ordered_names = [names[class_id] for class_id in sorted(names)]
    return names, ordered_names


def compare_class_mappings(raw_names, registry: dict[int, str]) -> dict:
    checkpoint_names, ordered_names = normalize_class_names(raw_names)
    expected_order = [registry[class_id] for class_id in sorted(registry)]
    checkpoint_order = [checkpoint_names[class_id] for class_id in sorted(checkpoint_names)]
    name_mismatches = [
        {
            "id": class_id,
            "checkpoint": checkpoint_names.get(class_id),
            "registry": registry.get(class_id),
        }
        for class_id in sorted(set(checkpoint_names) | set(registry))
        if checkpoint_names.get(class_id) != registry.get(class_id)
    ]
    return {
        "checkpoint_class_count": len(checkpoint_names),
        "registry_class_count": len(registry),
        "ids_match": sorted(checkpoint_names) == sorted(registry),
        "names_match": not name_mismatches,
        "ordering_match": ordered_names == expected_order,
        "name_mismatches": name_mismatches,
        "checkpoint_names": checkpoint_names,
        "ordered_names": ordered_names,
    }


def load_legacy_suggestion_yolo(checkpoint_path: Path | str | None = None, *,
                                yolo_loader=None) -> dict:
    """Load the verified legacy checkpoint strictly as suggestion-only inference."""
    path = _resolve_path(checkpoint_path or DEFAULT_YOLO_CHECKPOINT)
    if not path.is_file():
        raise YoloPreflightError(
            f"LEGACY_SUGGESTION_ONLY checkpoint does not exist: {path}"
        )
    digest = _sha256(path)
    if digest.casefold() != LEGACY_SUGGESTION_CHECKPOINT_SHA256.casefold():
        raise YoloPreflightError(
            f"LEGACY_SUGGESTION_ONLY checkpoint hash mismatch: {path}"
        )
    if yolo_loader is None:
        from ultralytics import YOLO
        yolo_loader = YOLO
    try:
        model = yolo_loader(str(path))
        names, ordered_names = normalize_class_names(model.names)
    except YoloPreflightError:
        raise
    except Exception as error:
        raise YoloPreflightError(
            f"LEGACY_SUGGESTION_ONLY checkpoint could not be loaded: "
            f"{type(error).__name__}: {error}"
        ) from error
    if ordered_names != list(LEGACY_SUGGESTION_CLASS_NAMES):
        raise YoloPreflightError(
            "LEGACY_SUGGESTION_ONLY embedded class names do not match the verified "
            "32-class legacy taxonomy."
        )
    if len(names) != 32 or sorted(names) != list(range(32)):
        raise YoloPreflightError(
            "LEGACY_SUGGESTION_ONLY checkpoint must preserve contiguous class IDs 0-31."
        )
    if _sha256(path) != digest:
        raise YoloPreflightError(
            "LEGACY_SUGGESTION_ONLY checkpoint changed while it was being verified."
        )
    return {
        "mode": "LEGACY_SUGGESTION_ONLY",
        "model": model,
        "checkpoint_path": str(path.resolve()),
        "checkpoint_sha256": digest,
        "class_names": dict(names),
        "activation_eligible": False,
    }


def load_inference_yolo(checkpoint_path: Path | str | None = None, *,
                        active_metadata_path: Path | str = ACTIVE_YOLO_METADATA,
                        yolo_loader=None) -> dict:
    """Prefer explicitly activated v1 models; otherwise permit only the pinned legacy proposer."""
    metadata_path = Path(active_metadata_path)
    if metadata_path.is_file():
        model, path, digest, comparison = load_preflighted_yolo(
            configured_path=checkpoint_path,
            active_metadata_path=metadata_path,
            yolo_loader=yolo_loader,
        )
        return {
            "mode": "ACTIVE_COMPATIBLE",
            "model": model,
            "checkpoint_path": str(path),
            "checkpoint_sha256": digest,
            "class_names": approved_yolo_classes(),
            "activation_eligible": True,
            "registry_comparison": comparison,
        }
    return load_legacy_suggestion_yolo(checkpoint_path, yolo_loader=yolo_loader)


def _read_active_metadata(path: Path, checkpoint_path: Path, digest: str,
                          registry: dict[int, str]) -> dict:
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise YoloPreflightError(
            f"YOLO preflight failed for checkpoint: {checkpoint_path}\n"
            "Active model provenance/activation metadata is missing or invalid.\n"
            "Image inference was not started. Stage and explicitly activate a verified model."
        ) from error
    if not isinstance(metadata, dict):
        raise YoloPreflightError(
            f"YOLO preflight failed for checkpoint: {checkpoint_path}\n"
            "Active model provenance/activation metadata has an invalid shape.\n"
            "Image inference was not started. Stage and explicitly activate a verified model."
        )

    registry_payload = {
        "registry_id": "newassetapp_yolo_detector_v1",
        "schema_version": 1,
        "classes": [{"id": class_id, "name": registry[class_id]}
                    for class_id in sorted(registry)],
    }
    candidate_root = path.resolve().parents[2] / "models" / "yolo_candidates"
    try:
        checkpoint_path.resolve().relative_to(candidate_root.resolve())
        candidate_is_staged = True
    except ValueError:
        candidate_is_staged = False
    valid = (
        candidate_is_staged
        and metadata.get("explicit_user_activation") is True
        and metadata.get("checkpoint_sha256") == digest
        and metadata.get("registry") == registry_payload
        and isinstance(metadata.get("provenance"), str)
        and bool(metadata["provenance"].strip())
        and isinstance(metadata.get("checkpoint_path"), str)
        and Path(metadata["checkpoint_path"]).resolve() == checkpoint_path.resolve()
    )
    if not valid:
        raise YoloPreflightError(
            f"YOLO preflight failed for checkpoint: {checkpoint_path}\n"
            "The checkpoint lacks valid, matching provenance and explicit activation metadata.\n"
            "Image inference was not started. Stage and explicitly activate a verified model."
        )
    return metadata


def load_preflighted_yolo(checkpoint_path: Path | str | None = None, *,
                          configured_path: Path | str | None = None,
                          registry: dict[int, str] | None = None,
                          active_metadata_path: Path | str = ACTIVE_YOLO_METADATA,
                          yolo_loader=None):
    registry = registry or approved_yolo_classes()
    metadata_path = Path(active_metadata_path)
    active = None
    if metadata_path.is_file():
        try:
            active = json.loads(metadata_path.read_text(encoding="utf-8"))
            active_path = Path(active.get("checkpoint_path", ""))
        except (OSError, json.JSONDecodeError, AttributeError) as error:
            raise YoloPreflightError(
                f"YOLO preflight failed: active model metadata is unreadable at {metadata_path}.\n"
                "Image inference was not started."
            ) from error
        if configured_path:
            configured = _resolve_path(configured_path)
            if configured != _resolve_path(active_path):
                raise YoloPreflightError(
                    f"YOLO preflight failed: configured checkpoint {configured} is not the "
                    f"explicitly activated checkpoint {active_path}.\nImage inference was not started."
                )
        path = _resolve_path(active_path)
        if not path.is_file():
            raise YoloPreflightError(
                f"YOLO preflight failed: explicitly activated checkpoint does not exist: {path}.\n"
                "Image inference was not started."
            )
    else:
        path = _resolve_path(configured_path or checkpoint_path or DEFAULT_YOLO_CHECKPOINT)

    if not path.is_file():
        raise YoloPreflightError(
            f"YOLO preflight failed: checkpoint file does not exist: {path}\n"
            f"Approved registry: {YOLO_REGISTRY_PATH} ({len(registry)} classes).\n"
            "Folder scan data is unchanged; image inference was not started. "
            "Place a manually trained checkpoint and authoritative labels under "
            "models/yolo_candidates/<candidate>/, verify it, and activate it with "
            "scripts/activate_yolo_checkpoint.py."
        )

    digest = _sha256(path)
    if metadata_path.is_file():
        active = _read_active_metadata(metadata_path, path, digest, registry)

    if yolo_loader is None:
        from ultralytics import YOLO
        yolo_loader = YOLO
    try:
        model = yolo_loader(str(path))
        comparison = compare_class_mappings(model.names, registry)
    except YoloPreflightError:
        raise
    except Exception as error:
        raise YoloPreflightError(
            f"YOLO preflight failed for checkpoint: {path}\n"
            f"The checkpoint could not be loaded or its embedded labels could not be read: "
            f"{type(error).__name__}: {error}\nImage inference was not started."
        ) from error

    if _sha256(path) != digest:
        raise YoloPreflightError(
            f"YOLO preflight failed: checkpoint changed while it was being verified: {path}.\n"
            "Image inference was not started."
        )

    differences = ", ".join(
        f"ID {item['id']}: checkpoint={item['checkpoint']!r}, registry={item['registry']!r}"
        for item in comparison["name_mismatches"]
    ) or "none"
    if (not comparison["ids_match"] or not comparison["names_match"]
            or not comparison["ordering_match"]):
        raise YoloPreflightError(
            f"YOLO model compatibility check failed.\n"
            f"Checkpoint: {path}\n"
            f"Checkpoint class count: {comparison['checkpoint_class_count']}; "
            f"approved registry class count: {comparison['registry_class_count']}.\n"
            f"IDs match: {comparison['ids_match']}; names match: {comparison['names_match']}; "
            f"ordering matches: {comparison['ordering_match']}.\n"
            f"Class differences: {differences}\n"
            f"Approved registry: {YOLO_REGISTRY_PATH} "
            f"(newassetapp_yolo_detector_v1, schema version 1).\n"
            "The checkpoint is historical-only and cannot create active detections. "
            "Folder scan data is retained; image inference was not started. "
            "Place a manually trained checkpoint and authoritative labels/configuration under "
            "models/yolo_candidates/<candidate>/, then run scripts/activate_yolo_checkpoint.py "
            "and explicitly confirm activation."
        )
    if active is None:
        raise YoloPreflightError(
            f"YOLO model compatibility check passed, but the checkpoint is not explicitly activated.\n"
            f"Checkpoint: {path}\n"
            f"Checkpoint and approved registry both contain {comparison['registry_class_count']} "
            "classes with identical IDs, names, and ordering.\n"
            "Folder scan data is retained; image inference was not started. "
            "Use the explicit activation workflow after verifying its provenance."
        )
    return model, path, digest, comparison


def _resolve_path(path: Path | str) -> Path:
    resolved = Path(path)
    return resolved.resolve() if resolved.is_absolute() else (APP_ROOT / resolved).resolve()


def activate_yolo_checkpoint(checkpoint_path: Path | str, labels_path: Path | str, *,
                             provenance: str, confirmed: bool,
                             app_root: Path | str = APP_ROOT, yolo_loader=None) -> dict:
    """Explicitly activate a staged detector only after exact label validation."""
    root = Path(app_root).resolve()
    candidates = (root / "models" / "yolo_candidates").resolve()
    checkpoint = Path(checkpoint_path).resolve()
    labels = Path(labels_path).resolve()
    try:
        checkpoint.relative_to(candidates)
        labels.relative_to(candidates)
    except ValueError as error:
        raise YoloPreflightError(
            f"Stage the checkpoint and authoritative labels under {candidates} before activation."
        ) from error
    if not confirmed:
        raise YoloPreflightError("Explicit user confirmation is required to activate a YOLO checkpoint.")
    if not isinstance(provenance, str) or not provenance.strip():
        raise YoloPreflightError("Checkpoint provenance is required for activation.")
    if not checkpoint.is_file() or not labels.is_file():
        raise YoloPreflightError("The staged checkpoint and authoritative labels file must both exist.")

    registry = approved_yolo_classes()
    try:
        label_names = labels.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        raise YoloPreflightError(f"Could not read the authoritative labels file: {labels}") from error
    expected_names = [registry[class_id] for class_id in sorted(registry)]
    if label_names != expected_names:
        raise YoloPreflightError(
            "Authoritative labels do not exactly match the approved registry by ID and order; "
            "checkpoint was not activated."
        )
    if yolo_loader is None:
        from ultralytics import YOLO
        yolo_loader = YOLO
    try:
        model = yolo_loader(str(checkpoint))
        comparison = compare_class_mappings(model.names, registry)
    except Exception as error:
        raise YoloPreflightError(
            f"Could not verify embedded checkpoint labels: {type(error).__name__}: {error}"
        ) from error
    if not (comparison["ids_match"] and comparison["names_match"]
            and comparison["ordering_match"]):
        raise YoloPreflightError(
            "Embedded checkpoint labels do not exactly match the approved registry; "
            "checkpoint was not activated."
        )

    registry_payload = {
        "registry_id": "newassetapp_yolo_detector_v1",
        "schema_version": 1,
        "classes": [{"id": class_id, "name": registry[class_id]}
                    for class_id in sorted(registry)],
    }
    metadata = {
        "checkpoint_path": str(checkpoint),
        "checkpoint_sha256": _sha256(checkpoint),
        "registry": registry_payload,
        "provenance": provenance.strip(),
        "explicit_user_activation": True,
        "activated_at": datetime.now(timezone.utc).isoformat(),
    }
    metadata_path = root / "data" / "models" / "active_yolo.json"
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix="active_yolo.", suffix=".tmp",
                                         dir=metadata_path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(metadata, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, metadata_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return metadata
