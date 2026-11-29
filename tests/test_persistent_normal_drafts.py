import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import hashlib
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.core.database import Database


class PersistentNormalDraftTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="persistent_normal_drafts_")
        self.db = Database(Path(self.td.name) / "app.sqlite3")
        self.db.initialize()
        source_dir = Path(self.td.name) / "source"
        source_dir.mkdir()
        source = source_dir / "crop.jpg"
        Image.new("RGB", (200, 200), "gray").save(source)
        source_id, _ = self.db.upsert_source_image({
            "path": str(source),
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "width": 200,
            "height": 200,
            "file_size": source.stat().st_size,
            "modified_ns": source.stat().st_mtime_ns,
        })
        raw = self.db.record_yolo_detection(
            source_id,
            model_id="fixture",
            model_digest="fixture",
            class_id=1,
            class_name="face",
            confidence=0.9,
            bbox_xyxy=[10, 10, 180, 180],
        )
        self.proposal_id = int(raw["proposal_id"])

    def tearDown(self):
        self.td.cleanup()

    def test_autosave_payload_reloads_all_independent_fields(self):
        payload = {
            "category": "body_images",
            "normal_main_tag": "boobs",
            "normal_subtags": ["cum"],
            "normal_body_images_cum_target": True,
            "normal_body_images_cum_evaluated": True,
            "normal_body_images_accessory_target": False,
            "normal_body_images_accessory_evaluated": True,
            "normal_body_images_completed": True,
            "normal_arousal_cnn_target": "aroused",
            "normal_corruption_cnn_target": "slut",
            "draft_schema_version": 1,
            "taxonomy_version": "test-v1",
        }
        self.db.save_normal_processing_draft(self.proposal_id, payload)
        reloaded = Database(self.db.path).load_normal_processing_draft(self.proposal_id)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded["category"], "body_images")
        self.assertTrue(reloaded["normal_body_images_cum_evaluated"])
        self.assertTrue(reloaded["normal_body_images_cum_target"])
        self.assertTrue(reloaded["normal_body_images_accessory_evaluated"])
        self.assertFalse(reloaded["normal_body_images_accessory_target"])
        self.assertEqual(reloaded["normal_arousal_cnn_target"], "aroused")
        self.assertEqual(reloaded["normal_corruption_cnn_target"], "slut")

    def test_pending_partial_and_stale_draft_are_distinct(self):
        payload = {
            "category": "body_images",
            "normal_main_tag": "boobs",
            "normal_body_images_cum_target": True,
            "normal_body_images_cum_evaluated": True,
            "normal_body_images_accessory_target": None,
            "normal_body_images_accessory_evaluated": False,
            "normal_body_images_completed": False,
            "stale_due_to_revision": True,
        }
        self.db.save_normal_processing_draft(self.proposal_id, payload)
        reloaded = self.db.load_normal_processing_draft(self.proposal_id)
        self.assertTrue(reloaded["normal_body_images_cum_evaluated"])
        self.assertTrue(reloaded["normal_body_images_cum_target"])
        self.assertFalse(reloaded["normal_body_images_accessory_evaluated"])
        self.assertIsNone(reloaded["normal_body_images_accessory_target"])
        self.assertTrue(reloaded["stale_due_to_revision"])

    def test_source_location_inheritance_override_and_clear(self):
        with self.db.connect() as connection:
            source_id = int(connection.execute(
                "SELECT source_image_id FROM asset_proposals WHERE id=?",
                (self.proposal_id,),
            ).fetchone()[0])
        inherited = self.db.record_yolo_detection(
            source_id, model_id="fixture", model_digest="fixture",
            class_id=2, class_name="boobs", confidence=.9,
            bbox_xyxy=[20, 20, 170, 170],
        )
        override = self.db.record_yolo_detection(
            source_id, model_id="fixture", model_digest="fixture",
            class_id=3, class_name="ass", confidence=.9,
            bbox_xyxy=[30, 30, 160, 160],
        )
        inherited_id = int(inherited["proposal_id"])
        override_id = int(override["proposal_id"])
        self.db.confirm_source_location(source_id, "home")

        self.db.save_normal_crop_choice(
            inherited_id, "body_images", main_tag="boobs",
            location="home", location_override=False,
            corruption_cnn_target="conservative",
        )
        self.db.save_normal_crop_choice(
            override_id, "body_images", main_tag="ass",
            location="park", location_override=True,
            corruption_cnn_target="conservative",
        )
        self.db.confirm_source_location(source_id, "beach")

        records = {int(row["id"]): row for row in self.db.normal_crop_records()}
        self.assertEqual(records[inherited_id]["effective_location_value"], "beach")
        self.assertEqual(records[inherited_id]["location_provenance"], "professional_review_source")
        self.assertEqual(records[override_id]["normal_location_value"], "park")

        self.db.save_normal_crop_choice(
            inherited_id, "body_images", main_tag="boobs",
            location=None, location_override=True,
            corruption_cnn_target="conservative",
        )
        records = {int(row["id"]): row for row in self.db.normal_crop_records()}
        self.assertIsNone(records[inherited_id]["normal_location_value"])

    def test_exact_source_location_propagation_matrix_across_restart(self):
        with self.db.connect() as connection:
            source_a = int(connection.execute(
                "SELECT source_image_id FROM asset_proposals WHERE id=?",
                (self.proposal_id,),
            ).fetchone()[0])

        source_b_path = Path(self.td.name) / "source-b.png"
        Image.new("RGB", (200, 200), "blue").save(source_b_path)
        source_b, _ = self.db.upsert_source_image({
            "path": str(source_b_path),
            "sha256": hashlib.sha256(source_b_path.read_bytes()).hexdigest(),
            "width": 200,
            "height": 200,
            "file_size": source_b_path.stat().st_size,
            "modified_ns": source_b_path.stat().st_mtime_ns,
        })
        source_b_detection = self.db.record_yolo_detection(
            source_b, model_id="fixture", model_digest="fixture",
            class_id=1, class_name="face", confidence=.9,
            bbox_xyxy=[10, 10, 180, 180],
        )

        source_a_detections = []
        for class_id, class_name in ((2, "boobs"), (3, "ass"), (4, "pussy")):
            source_a_detections.append(self.db.record_yolo_detection(
                source_a, model_id="fixture", model_digest="fixture",
                class_id=class_id, class_name=class_name, confidence=.9,
                bbox_xyxy=[10 + class_id, 10 + class_id, 180, 180],
            ))
        source_a_ids = [int(row["proposal_id"]) for row in source_a_detections]

        self.db.confirm_source_location(source_a, "home")
        for proposal_id in source_a_ids:
            self.db.save_normal_crop_choice(
                proposal_id, "body_images", main_tag="boobs",
                location="home", location_selection_state="inherited",
                corruption_cnn_target="conservative",
            )
        source_b_id = int(source_b_detection["proposal_id"])
        self.db.save_normal_crop_choice(
            source_b_id, "body_images", main_tag="face",
            location=None, location_selection_state="inherited",
            corruption_cnn_target="conservative",
        )

        before = {int(row["id"]): row for row in self.db.normal_crop_records()}
        self.assertEqual(
            {before[proposal_id]["effective_location_value"] for proposal_id in source_a_ids},
            {"home"},
        )
        self.assertIsNone(before[source_b_id]["effective_location_value"])

        self.db.save_normal_crop_choice(
            source_a_ids[0], "body_images", main_tag="boobs",
            location="office", location_selection_state="override",
            corruption_cnn_target="conservative",
        )
        self.db.save_normal_crop_choice(
            source_a_ids[1], "body_images", main_tag="ass",
            location=None, location_selection_state="cleared",
            corruption_cnn_target="conservative",
        )
        self.db.confirm_source_location(source_a, "class")

        changed = {int(row["id"]): row for row in self.db.normal_crop_records()}
        self.assertEqual(changed[source_a_ids[2]]["effective_location_value"], "class")
        self.assertEqual(changed[source_a_ids[0]]["effective_location_value"], "office")
        self.assertIsNone(changed[source_a_ids[1]]["effective_location_value"])
        self.assertIsNone(changed[source_b_id]["effective_location_value"])
        self.assertEqual(changed[source_a_ids[0]]["location_selection_state"], "override")
        self.assertEqual(changed[source_a_ids[1]]["location_selection_state"], "cleared")

        reopened = Database(self.db.path)
        reopened.initialize()
        reloaded = {int(row["id"]): row for row in reopened.normal_crop_records()}
        self.assertEqual(reloaded[source_a_ids[2]]["effective_location_value"], "class")
        self.assertEqual(reloaded[source_a_ids[0]]["effective_location_value"], "office")
        self.assertIsNone(reloaded[source_a_ids[1]]["effective_location_value"])
        self.assertIsNone(reloaded[source_b_id]["effective_location_value"])

    def test_discard_removes_only_the_draft(self):
        self.db.save_normal_processing_draft(
            self.proposal_id,
            {"category": "clothing", "normal_clothing_broad_family": "skirt"},
        )
        self.assertTrue(self.db.discard_normal_processing_draft(self.proposal_id))
        self.assertIsNone(self.db.load_normal_processing_draft(self.proposal_id))
        with self.db.connect() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM asset_proposals WHERE id=?",
                    (self.proposal_id,),
                ).fetchone()[0],
                1,
            )


if __name__ == "__main__":
    unittest.main()
