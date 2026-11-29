from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from app.core.database import Database
from app.core.output_exporter import build_normal_output_plan, export_normal_output
from app.core.training_source_exporter import export_training_source_bundle
from TrainingDatasetStudio.studio.config import StudioConfig
from TrainingDatasetStudio.studio.importer import BundleImporter
from TrainingDatasetStudio.studio.store import StudioStore


ROOT = Path(__file__).resolve().parents[1]
REGISTRY_ID = "newassetapp_yolo_detector_v1"


class FullbodyCorrectionTrainingHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fullbody_training_handoff_")
        self.root = Path(self.temp.name)
        self.source_path = self.root / "source.png"
        image = Image.new("RGBA", (500, 240), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        for index, left in enumerate((10, 130, 250, 370)):
            draw.rectangle((left + 8, 48, left + 82, 190),
                           fill=(40 + index * 30, 120, 180, 255))
        image.save(self.source_path)
        image.close()
        self.source_hash = hashlib.sha256(self.source_path.read_bytes()).hexdigest()
        self.database = Database(self.root / "app.sqlite3")
        self.database.initialize()
        self.source_id, _ = self.database.upsert_source_image({
            "path": str(self.source_path.resolve()),
            "sha256": self.source_hash,
            "width": 500,
            "height": 240,
            "file_size": self.source_path.stat().st_size,
            "modified_ns": self.source_path.stat().st_mtime_ns,
        })
        registry_path = ROOT / "TrainingDatasetStudio" / "registries" / "yolo_detector_v1.json"
        self.registry = json.loads(registry_path.read_text(encoding="utf-8"))
        self.class_ids = {row["name"]: int(row["id"]) for row in self.registry["classes"]}

    def tearDown(self):
        self.temp.cleanup()

    def _four_confirmed_fullbody_crops(self):
        proposals = []
        targets = ("clothed", "bra", "panty", "topless")
        for index, left in enumerate((0, 120, 240, 360)):
            detection = self.database.record_yolo_detection(
                self.source_id,
                model_id="fixture",
                model_digest="disposable-fullbody-fixture",
                class_id=self.class_ids["fullbody_clothed"],
                class_name="fullbody_clothed",
                confidence=.9,
                bbox_xyxy=[left, 40, left + 100, 200],
            )
            proposal_id = int(detection["proposal_id"])
            self.database.save_normal_crop_choice(
                proposal_id, "fullbody", main_tag="clothed", fullbody_state="clothed",
                subtags=[targets[index]] if targets[index] != "clothed" else [],
                corruption_cnn_target="conservative")
            self.database.ensure_active_detection_crop(int(detection["detection_id"]))
            self.database.confirm_normal_crop_human_tags(proposal_id)
            proposals.append(proposal_id)
        return proposals

    def test_fullbody_class_only_and_combined_corrections(self):
        cases = (
            ("fullbody_topless", 29, [20, 20, 120, 170]),
            ("fullbody_bottomless", 30, [30, 30, 130, 180]),
        )
        for source_name, source_id, original_bbox in cases:
            detection = self.database.record_yolo_detection(
                self.source_id, model_id="legacy-fixture", model_digest="legacy",
                class_id=source_id, class_name=source_name, confidence=.8, bbox_xyxy=original_bbox)
            correction_id = self.database.save_yolo_annotation_correction(
                detection["proposal_id"], self.class_ids["fullbody_bare"], REGISTRY_ID)
            effective = self.database.effective_detection_state(detection["proposal_id"])
            self.assertEqual((effective["class_id"], effective["class_name"]),
                             (self.class_ids["fullbody_bare"], "fullbody_bare"))
            self.assertEqual(effective["bbox_xyxy"], [float(value) for value in original_bbox])
            with self.database.connect() as connection:
                original = connection.execute(
                    "SELECT class_id,class_name,x1,y1,x2,y2 FROM yolo_detections WHERE id=?",
                    (detection["detection_id"],),
                ).fetchone()
                correction = connection.execute(
                    "SELECT corrected_payload_json FROM correction_records WHERE id=?",
                    (correction_id,),
                ).fetchone()
            self.assertEqual(tuple(original), (source_id, source_name, *map(float, original_bbox)))
            payload = json.loads(correction["corrected_payload_json"])
            self.assertTrue(payload["class_correction"])
            self.assertFalse(payload["bbox_correction"])
            self.assertEqual(payload["legacy_fullbody_state"],
                             "topless" if source_name == "fullbody_topless" else "bottomless")

        combined = self.database.record_yolo_detection(
            self.source_id, model_id="legacy-fixture", model_digest="legacy",
            class_id=30, class_name="fullbody_bottomless", confidence=.8,
            bbox_xyxy=[40, 35, 140, 185])
        corrected_bbox = [45, 30, 150, 190]
        correction_id = self.database.save_yolo_annotation_correction(
            combined["proposal_id"], self.class_ids["fullbody_bare"], REGISTRY_ID,
            bbox_xyxy=corrected_bbox)
        effective = self.database.effective_detection_state(combined["proposal_id"])
        self.assertEqual(effective["class_name"], "fullbody_bare")
        self.assertEqual(effective["bbox_xyxy"], corrected_bbox)
        with self.database.connect() as connection:
            original = connection.execute(
                "SELECT class_id,class_name,x1,y1,x2,y2 FROM yolo_detections WHERE id=?",
                (combined["detection_id"],),
            ).fetchone()
            correction = connection.execute(
                "SELECT corrected_payload_json FROM correction_records WHERE id=?",
                (correction_id,),
            ).fetchone()
        self.assertEqual(tuple(original), (30, "fullbody_bottomless", 40.0, 35.0, 140.0, 185.0))
        payload = json.loads(correction["corrected_payload_json"])
        self.assertTrue(payload["class_correction"])
        self.assertTrue(payload["bbox_correction"])
        self.assertEqual(payload["legacy_fullbody_state"], "bottomless")

        invalid = self.database.record_yolo_detection(
            self.source_id, model_id="legacy-fixture", model_digest="legacy",
            class_id=30, class_name="fullbody_bottomless", confidence=.8,
            bbox_xyxy=[10, 10, 100, 100])
        with self.assertRaisesRegex(ValueError, "within source image"):
            self.database.save_yolo_annotation_correction(
                invalid["proposal_id"], self.class_ids["fullbody_clothed"], REGISTRY_ID,
                bbox_xyxy=[20, 20, 10, 30])
        with self.database.connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM correction_records WHERE proposal_id=?",
                (invalid["proposal_id"],),
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_human_fullbody_confirmation_creates_no_cnn_example_before_export(self):
        proposals = self._four_confirmed_fullbody_crops()
        examples = [row for row in self.database.current_training_examples(
            "unified_body_images_fullbody", task_head="fullbody")
                    if row["proposal_id"] in proposals]
        self.assertEqual(examples, [])
        self.assertEqual(self.database.normal_crop_export_count(), 0)
        self.assertFalse((self.root / "normal_output").exists())

    def test_four_confirmed_cnn_crops_with_user_facing_export(self):
        proposals = self._four_confirmed_fullbody_crops()
        self.assertEqual(self.database.current_training_examples(
            "unified_body_images_fullbody", task_head="fullbody"), [])
        output_root = self.root / "normal_output"
        plan = build_normal_output_plan(self.database, output_root, proposals)
        self.assertEqual(plan["item_count"], 4, plan["skipped"])
        result = export_normal_output(self.database, plan)
        self.assertEqual((result["written_count"], result["failure_count"]), (4, 0),
                         result["failures"])
        files = list(output_root.rglob("*.webp"))
        self.assertEqual(len(files), 4)
        examples = [row for row in self.database.current_training_examples(
            "unified_body_images_fullbody", task_head="fullbody")
                    if row["proposal_id"] in proposals]
        self.assertEqual(len(examples), 4)

    def test_four_crops_import_into_studio_idempotently(self):
        proposals = self._four_confirmed_fullbody_crops()
        output_root = self.root / "normal_output"
        plan = build_normal_output_plan(self.database, output_root, proposals)
        self.assertEqual(plan["item_count"], 4, plan["skipped"])
        result = export_normal_output(self.database, plan)
        self.assertEqual((result["written_count"], result["failure_count"]), (4, 0),
                         result["failures"])
        examples = [row for row in self.database.current_training_examples(
            "unified_body_images_fullbody", task_head="fullbody")
                    if row["proposal_id"] in proposals]
        self.assertEqual(len(examples), 4)

        bundle = export_training_source_bundle(self.database, self.root / "bundles")
        manifest = json.loads(Path(bundle["manifest"]).read_text(encoding="utf-8"))
        cnn_records = [row for row in manifest["records"]
                       if row["task"] == "fullbody_state_classification"]
        self.assertEqual(len(cnn_records), 4)
        self.assertTrue(all(row["media"]["role"] == "authoritative_detection_crop"
                            for row in cnn_records))
        self.assertEqual({row["labels"]["class_label"] for row in cnn_records},
                         {"clothed", "bra", "panty", "topless"})

        config = StudioConfig(root=self.root / "studio")
        config.ensure_directories()
        shutil.copytree(ROOT / "TrainingDatasetStudio" / "contracts",
                        config.contract_dir, dirs_exist_ok=True)
        store = StudioStore(config.database_path)
        store.initialize()
        importer = BundleImporter(config, store)
        imported = importer.import_bundle(bundle["directory"])
        self.assertEqual((imported["accepted"], imported["quarantined"]), (8, 0))
        records = [row for row in store.list_records(task="fullbody_state_classification")
                   if row["status"] == "accepted"]
        self.assertEqual(len(records), 4)
        corruption_records = [row for row in store.list_records(task="corruption_classification")
                              if row["status"] == "accepted"]
        self.assertEqual(len(corruption_records), 4)
        self.assertTrue(all(Path(row["media_path"]).is_file() for row in records))
        with store.connect() as connection:
            imported_bundle = connection.execute(
                "SELECT id,bundle_id,bundle_sha256 FROM bundles"
            ).fetchone()
            segment_rows = connection.execute(
                """SELECT r.id record_db_id,r.external_id,r.bundle_id,r.task,r.source_sha256,
                          r.model_id,r.registry_id,r.registry_version,tb.task segment_task,
                          tb.model_id segment_model_id,tb.registry_id segment_registry_id,
                          tb.registry_version segment_registry_version,tbr.training_identity
                   FROM records r JOIN training_bundle_records tbr ON tbr.record_id=r.id
                   JOIN training_bundles tb ON tb.id=tbr.training_bundle_id
                   WHERE r.task='fullbody_state_classification' ORDER BY r.external_id"""
            ).fetchall()
            initial_counts = {
                status: connection.execute(
                    "SELECT COUNT(*) FROM records WHERE bundle_id=? AND status=?",
                    (imported_bundle["id"], status),
                ).fetchone()[0]
                for status in ("accepted", "warning", "quarantined", "rejected")
            }
        self.assertEqual(imported_bundle["bundle_id"], manifest["bundle_id"])
        self.assertEqual(imported_bundle["bundle_sha256"], manifest["bundle_sha256"])
        self.assertEqual(initial_counts, {
            "accepted": 8, "warning": 0, "quarantined": 0, "rejected": 0,
        })
        self.assertEqual(len(segment_rows), 4)
        self.assertEqual(
            {row["task"] for row in segment_rows},
            {"fullbody_state_classification"},
        )
        manifest_records = {row["record_id"]: row for row in manifest["records"]}

        def record_identity_snapshot():
            imported_records = store.list_records(task="fullbody_state_classification")
            self.assertEqual(len(imported_records), 4)
            snapshot = []
            for row in imported_records:
                original = row["original"]
                media = original["media"]
                structured = original["labels"]["structured"]
                self.assertEqual(row["status"], "accepted")
                self.assertTrue(row["training_eligible"])
                self.assertEqual(row["external_id"], original["record_id"])
                self.assertIn(row["external_id"], manifest_records)
                self.assertEqual(original["task"], "fullbody_state_classification")
                self.assertEqual(row["source_sha256"], original["source"]["sha256"])
                self.assertEqual(structured["output_group"], "fullbody")
                self.assertEqual(media["role"], "authoritative_detection_crop")
                self.assertEqual(media["source_sha256"], row["source_sha256"])
                self.assertEqual(
                    tuple(media["bbox_xyxy"]),
                    tuple(original["annotation"]["target_bbox_xyxy"]),
                )
                snapshot.append((
                    row["id"], row["bundle_id"], row["external_id"], row["task"],
                    row["source_sha256"], row["model_id"], row["registry_id"],
                    row["registry_version"], row["class_label"],
                    structured["output_group"], media["role"], media["sha256"],
                    media["source_sha256"], tuple(media["bbox_xyxy"]),
                    tuple(original["annotation"]["target_bbox_xyxy"]),
                ))
            return tuple(sorted(snapshot, key=lambda value: value[2]))

        first_identity = record_identity_snapshot()
        self.assertEqual({row[9] for row in first_identity}, {"fullbody"})
        self.assertEqual(len({(row[11], row[12], row[13]) for row in first_identity}), 4)
        segment_identity = tuple(
            (row["task"], row["segment_task"], row["segment_model_id"],
             row["segment_registry_id"], row["segment_registry_version"],
             row["training_identity"])
            for row in segment_rows
        )
        self.assertEqual({row["segment_task"] for row in segment_rows}, {"shared_cnn"})
        self.assertEqual({row["segment_model_id"] for row in segment_rows},
                         {"unified_body_images_fullbody_cnn"})
        for row in segment_rows:
            self.assertEqual(row["segment_registry_id"], row["registry_id"])
            self.assertEqual(row["segment_registry_version"], row["registry_version"])
        self.assertEqual(len({row["training_identity"] for row in segment_rows}), 4)

        duplicate = importer.import_bundle(bundle["directory"])
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["bundle_id"], manifest["bundle_id"])
        self.assertEqual(duplicate["bundle_sha256"], manifest["bundle_sha256"])
        self.assertEqual(duplicate["record_count"], 0)
        self.assertEqual(duplicate["already_present"], 8)
        self.assertEqual(
            {status: duplicate[status]
             for status in ("accepted", "warning", "quarantined", "rejected")},
            initial_counts,
        )
        self.assertEqual(record_identity_snapshot(), first_identity)
        with store.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM bundles").fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM records").fetchone()[0],
                8,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM training_bundle_records"
                ).fetchone()[0],
                8,
            )
            segment_rows_after = connection.execute(
                """SELECT r.task,tb.task segment_task,tb.model_id segment_model_id,
                          tb.registry_id segment_registry_id,tb.registry_version segment_registry_version,
                          tbr.training_identity
                   FROM records r JOIN training_bundle_records tbr ON tbr.record_id=r.id
                   JOIN training_bundles tb ON tb.id=tbr.training_bundle_id
                   WHERE r.task='fullbody_state_classification' ORDER BY r.external_id"""
            ).fetchall()
        self.assertEqual(tuple(
            (row["task"], row["segment_task"], row["segment_model_id"],
             row["segment_registry_id"], row["segment_registry_version"],
             row["training_identity"])
            for row in segment_rows_after
        ), segment_identity)


if __name__ == "__main__":
    unittest.main()
