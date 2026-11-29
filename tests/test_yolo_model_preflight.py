from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app.core.database import Database
from app.core.inference import ImageAssetAnalyzer
from app.core.yolo_model import (
    YoloPreflightError,
    activate_yolo_checkpoint,
    compare_class_mappings,
    LEGACY_SUGGESTION_CHECKPOINT_SHA256,
    LEGACY_SUGGESTION_CLASS_NAMES,
    load_legacy_suggestion_yolo,
    load_inference_yolo,
    load_preflighted_yolo,
)
from app.core.yolo_registry import approved_yolo_classes
from app.workers.analysis_worker import AnalysisWorker


ROOT = Path(__file__).resolve().parents[1]


class YoloModelPreflightTests(unittest.TestCase):
    def setUp(self):
        self.registry = approved_yolo_classes()
        self.names = [self.registry[index] for index in sorted(self.registry)]

    def _checkpoint(self, root: Path) -> Path:
        path = root / "models" / "yolo_candidates" / "candidate" / "best.pt"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"disposable mocked checkpoint")
        return path

    @staticmethod
    def _loader(names):
        return lambda _path: SimpleNamespace(names=names)

    def test_exact_31_class_mapping_passes_explicit_activation_and_preflight(self):
        comparison = compare_class_mappings(dict(enumerate(self.names)), self.registry)
        self.assertTrue(comparison["ids_match"])
        self.assertTrue(comparison["names_match"])
        self.assertTrue(comparison["ordering_match"])

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoint = self._checkpoint(root)
            labels = checkpoint.parent / "classes.txt"
            labels.write_text("\n".join(self.names) + "\n", encoding="utf-8")
            with patch("app.core.yolo_model.approved_yolo_classes", return_value=self.registry):
                with self.assertRaisesRegex(YoloPreflightError, "Explicit user confirmation"):
                    activate_yolo_checkpoint(
                        checkpoint, labels, provenance="fixture", confirmed=False,
                        app_root=root, yolo_loader=self._loader(dict(enumerate(self.names))))
                metadata = activate_yolo_checkpoint(
                    checkpoint, labels, provenance="manual Colab fixture", confirmed=True,
                    app_root=root, yolo_loader=self._loader(dict(enumerate(self.names))))
            self.assertTrue(metadata["explicit_user_activation"])
            model, resolved, digest, verified = load_preflighted_yolo(
                configured_path=checkpoint,
                registry=self.registry,
                active_metadata_path=root / "data" / "models" / "active_yolo.json",
                yolo_loader=self._loader(dict(enumerate(self.names))),
            )
            self.assertEqual(model.names, dict(enumerate(self.names)))
            self.assertEqual(resolved, checkpoint.resolve())
            self.assertEqual(digest, hashlib.sha256(checkpoint.read_bytes()).hexdigest())
            self.assertTrue(verified["names_match"])

    def test_count_missing_renamed_and_reordered_mappings_fail_exactly(self):
        with self.subTest("different count"):
            result = compare_class_mappings(self.names + ["legacy_extra"], self.registry)
            self.assertEqual(result["checkpoint_class_count"], 32)
            self.assertFalse(result["ids_match"])
            self.assertFalse(result["names_match"])

        with self.subTest("missing name"):
            names = list(self.names)
            names.pop()
            result = compare_class_mappings(names, self.registry)
            self.assertEqual(result["checkpoint_class_count"], 30)
            self.assertFalse(result["ids_match"])

        with self.subTest("renamed class"):
            names = list(self.names)
            names[5] = "legacy_renamed"
            result = compare_class_mappings(names, self.registry)
            self.assertTrue(result["ids_match"])
            self.assertFalse(result["names_match"])

        with self.subTest("reordered IDs"):
            names = list(self.names)
            names[0], names[1] = names[1], names[0]
            result = compare_class_mappings(names, self.registry)
            self.assertTrue(result["ids_match"])
            self.assertFalse(result["names_match"])
            self.assertFalse(result["ordering_match"])

    def test_duplicate_ids_and_legacy_32_class_mapping_are_rejected_without_remapping(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            compare_class_mappings([(0, "person"), (0, "face")], self.registry)

        manifest = json.loads((ROOT / "models" / "model_manifest.json").read_text(encoding="utf-8"))
        legacy_names = manifest["models"]["yolo"]["class_names"]
        result = compare_class_mappings(legacy_names, self.registry)
        self.assertEqual(len(legacy_names), 32)
        self.assertEqual(result["checkpoint_names"][7], "action_event")
        self.assertEqual(self.registry[7], "boobs_cover_item")
        self.assertEqual(result["checkpoint_names"][12], "location_home")
        self.assertEqual(self.registry[12], "fullbody_shower")
        self.assertFalse(result["ids_match"])
        self.assertFalse(result["names_match"])

    def test_incompatible_embedded_labels_cannot_be_activated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoint = self._checkpoint(root)
            labels = checkpoint.parent / "classes.txt"
            labels.write_text("\n".join(self.names) + "\n", encoding="utf-8")
            incorrect_names = list(self.names)
            incorrect_names[7] = "action_event"
            with patch("app.core.yolo_model.approved_yolo_classes", return_value=self.registry):
                with self.assertRaisesRegex(YoloPreflightError, "Embedded checkpoint labels"):
                    activate_yolo_checkpoint(
                        checkpoint, labels, provenance="unverified fixture", confirmed=True,
                        app_root=root, yolo_loader=self._loader(incorrect_names))
            self.assertFalse((root / "data" / "models" / "active_yolo.json").exists())

    def test_preflight_reports_exact_checkpoint_registry_mismatch_before_inference(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkpoint = root / "legacy.pt"
            checkpoint.write_bytes(b"mocked legacy checkpoint")
            legacy_names = json.loads(
                (ROOT / "models" / "model_manifest.json").read_text(encoding="utf-8")
            )["models"]["yolo"]["class_names"]
            with self.assertRaises(YoloPreflightError) as raised:
                load_preflighted_yolo(
                    configured_path=checkpoint,
                    registry=self.registry,
                    active_metadata_path=root / "no-active-model.json",
                    yolo_loader=self._loader(legacy_names),
                )
            message = str(raised.exception)
            self.assertIn(str(checkpoint.resolve()), message)
            self.assertIn("Checkpoint class count: 32", message)
            self.assertIn("approved registry class count: 31", message)
            self.assertIn("IDs match: False", message)
            self.assertIn("names match: False", message)
            self.assertIn("ordering matches: False", message)
            self.assertIn("image inference was not started", message)

    def test_verified_legacy_checkpoint_loads_only_as_32_class_suggestions(self):
        names = dict(enumerate(LEGACY_SUGGESTION_CLASS_NAMES))
        loaded = load_inference_yolo(
            checkpoint_path=ROOT / "models" / "yolo" / "best.pt",
            active_metadata_path=ROOT / "data" / "models" / "no-active-model.json",
            yolo_loader=self._loader(names),
        )
        self.assertEqual(loaded["mode"], "LEGACY_SUGGESTION_ONLY")
        self.assertEqual(loaded["checkpoint_sha256"].casefold(),
                         LEGACY_SUGGESTION_CHECKPOINT_SHA256.casefold())
        self.assertEqual(len(loaded["class_names"]), 32)
        self.assertEqual(loaded["class_names"][17], "location_outdoor")
        self.assertEqual(loaded["class_names"][31], "fullbody_bare")
        self.assertFalse(loaded["activation_eligible"])

    def test_legacy_checkpoint_hash_mismatch_cannot_enter_suggestion_mode(self):
        with tempfile.TemporaryDirectory() as temporary:
            checkpoint = Path(temporary) / "changed.pt"
            checkpoint.write_bytes(b"not the approved legacy checkpoint")
            with self.assertRaisesRegex(YoloPreflightError, "hash mismatch"):
                load_legacy_suggestion_yolo(
                    checkpoint, yolo_loader=self._loader(dict(enumerate(self.names))))

    def test_incompatible_preflight_does_not_write_or_change_detections(self):
        with tempfile.TemporaryDirectory(prefix="yolo_preflight_db_") as temporary:
            root = Path(temporary)
            database_path = root / "disposable.sqlite3"
            database = Database(database_path)
            database.initialize()
            source = root / "source.png"
            source.write_bytes(b"disposable source bytes")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            source_id, _ = database.upsert_source_image({
                "path": str(source.resolve()), "sha256": digest, "width": 20,
                "height": 20, "file_size": source.stat().st_size,
                "modified_ns": source.stat().st_mtime_ns,
            })
            existing = database.record_yolo_detection(
                source_id, model_id="valid-existing", model_digest="prior-valid-digest",
                class_id=0, class_name="person", confidence=.9,
                bbox_xyxy=[1, 1, 10, 10])
            with database.connect() as connection:
                before = (
                    [tuple(row) for row in connection.execute(
                        "SELECT id,source_image_id,model_id,model_digest,class_id,class_name "
                        "FROM yolo_detections ORDER BY id")],
                    [tuple(row) for row in connection.execute(
                        "SELECT id,detection_id,category,review_status FROM asset_proposals ORDER BY id")],
                )

            worker = AnalysisWorker(database_path, folder=None)
            failures = []
            worker.failed.connect(failures.append)
            with patch("app.workers.analysis_worker.ImageAssetAnalyzer",
                       side_effect=YoloPreflightError(
                           "YOLO model compatibility check failed; image inference was not started.")) as factory:
                worker.run()
            factory.assert_called_once()
            self.assertEqual(len(failures), 1)
            self.assertIn("YOLO model compatibility check failed", failures[0])

            with database.connect() as connection:
                after = (
                    [tuple(row) for row in connection.execute(
                        "SELECT id,source_image_id,model_id,model_digest,class_id,class_name "
                        "FROM yolo_detections ORDER BY id")],
                    [tuple(row) for row in connection.execute(
                        "SELECT id,detection_id,category,review_status FROM asset_proposals ORDER BY id")],
                )
                inference_status = connection.execute(
                    "SELECT inference_status FROM source_images WHERE id=?", (source_id,)
                ).fetchone()[0]
            self.assertEqual(after, before)
            self.assertEqual(inference_status, "pending")
            self.assertIsNotNone(existing["proposal_id"])

    def test_compatible_inference_persists_verified_ids_without_rewriting_existing_detections(self):
        class FakeBox:
            cls = SimpleNamespace(item=lambda: 7)
            conf = SimpleNamespace(item=lambda: .85)
            xyxy = [SimpleNamespace(tolist=lambda: [2.0, 3.0, 20.0, 22.0])]

        with tempfile.TemporaryDirectory(prefix="yolo_compatible_db_") as temporary:
            root = Path(temporary)
            database = Database(root / "disposable.sqlite3")
            database.initialize()
            source = root / "source.png"
            Image.new("RGB", (30, 30), (40, 80, 120)).save(source)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            source_id, _ = database.upsert_source_image({
                "path": str(source.resolve()), "sha256": digest, "width": 30,
                "height": 30, "file_size": source.stat().st_size,
                "modified_ns": source.stat().st_mtime_ns,
            })
            previous = database.record_yolo_detection(
                source_id, model_id="prior-valid-model", model_digest="prior-digest",
                class_id=7, class_name=self.registry[7], confidence=.8,
                bbox_xyxy=[2, 3, 20, 22])
            before = database.detections_for_source(source_id)

            names = dict(enumerate(self.names))
            fake_model = SimpleNamespace(
                names=names,
                predict=lambda *args, **kwargs: [SimpleNamespace(boxes=[FakeBox()], names=names)],
            )
            comparison = compare_class_mappings(names, self.registry)
            identity = {
                "mode": "ACTIVE_COMPATIBLE",
                "model": fake_model,
                "checkpoint_path": str(root / "verified.pt"),
                "checkpoint_sha256": "verified-digest",
                "class_names": names,
                "activation_eligible": True,
                "registry_comparison": comparison,
            }
            with patch("app.core.inference.load_inference_yolo",
                       return_value=identity) as inference_loader:
                with patch("app.core.shared_model_artifacts.load_active_shared_model",
                           return_value=(None, None)):
                    analyzer = ImageAssetAnalyzer(
                        yolo_path=root / "verified.pt",
                        cnn_path=root / "unavailable-clothing-model.pth",
                    )
                    result = analyzer.analyze(database, {
                        "id": source_id, "path": str(source.resolve()),
                        "content_sha256": digest, "width": 30, "height": 30,
                    })
            inference_loader.assert_called_once()
            self.assertEqual(result["detections"], 1)
            after = database.detections_for_source(source_id)
            self.assertEqual(tuple(before[0][key] for key in ("class_id", "class_name", "model_digest")),
                             (7, self.registry[7], "prior-digest"))
            self.assertEqual(
                {(row["class_id"], row["class_name"], row["model_digest"]) for row in after},
                {(7, self.registry[7], "prior-digest"), (7, self.registry[7], "verified-digest")},
            )
            self.assertIsNotNone(previous["proposal_id"])


if __name__ == "__main__":
    unittest.main()
