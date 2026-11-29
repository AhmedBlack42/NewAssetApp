from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from app.config import AppConfig
from app.core.database import Database
from app.core.training_source_exporter import export_training_source_bundle
from app.gui.main_window import MainWindow


ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "TrainingDatasetStudio" / "registries" / "yolo_detector_v1.json"
LEGACY_MODEL_MANIFEST_PATH = ROOT / "models" / "model_manifest.json"


class ProfessionalClassCorrectionGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        cls.registry_id = registry["registry_id"]
        from app.core.yolo_registry import approved_yolo_classes
        cls.class_ids = {name: class_id for class_id, name in approved_yolo_classes().items()}
        cls.registry = registry
        legacy_model = json.loads(
            LEGACY_MODEL_MANIFEST_PATH.read_text(encoding="utf-8")
        )["models"]["yolo"]
        cls.legacy_class_ids = {
            name: class_id for class_id, name in enumerate(legacy_model["class_names"])
        }

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="yolo_class_correction_gui_")
        self.root = Path(self.temp.name)
        self.source_path = self.root / "source.png"
        Image.new("RGB", (240, 180), "teal").save(self.source_path)
        self.database = Database(self.root / "newassetapp.sqlite3")
        self.database.initialize()
        self.source_id, _ = self.database.upsert_source_image({
            "path": str(self.source_path.resolve()),
            "sha256": hashlib.sha256(self.source_path.read_bytes()).hexdigest(),
            "width": 240,
            "height": 180,
            "file_size": self.source_path.stat().st_size,
            "modified_ns": self.source_path.stat().st_mtime_ns,
        })
        self.bbox = [20, 25, 180, 155]
        detection = self.database.record_yolo_detection(
            self.source_id,
            model_id="legacy_yolo_fixture",
            model_digest="observed-legacy-location-model",
            class_id=self.legacy_class_ids["location_bed"],
            class_name="location_bed",
            confidence=.91,
            bbox_xyxy=self.bbox,
        )
        self.detection_id = int(detection["detection_id"])
        self.proposal_id = int(detection["proposal_id"])
        self.window = MainWindow(
            AppConfig(data_dir_override=self.root / "app_data"),
            self.database,
        )
        self.window._active_source_id = self.source_id
        self.window._all_detection_boxes = self.database.detections_for_source(self.source_id)
        self.window._refresh_professional_detection_view()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.temp.cleanup()

    def _select_class(self, class_name: str) -> int:
        class_id = self.class_ids[class_name]
        index = self.window.inspector_class_combo.findData(class_id)
        self.assertGreaterEqual(index, 0)
        self.window.inspector_class_combo.setCurrentIndex(index)
        self.app.processEvents()
        self.assertTrue(self.window.inspector_class_button.isEnabled())
        return class_id

    def test_location_bed_to_location_bar_saves_class_only_and_refreshes(self):
        self.assertEqual(
            self.window.inspector_class_combo.currentText().replace(" ", "_").casefold(),
            "location_bed",
        )
        self.assertIsNone(self.window.inspector_class_combo.currentData())
        self.assertFalse(self.window.inspector_class_button.isEnabled())
        with self.database.connect() as connection:
            bbox_review_count_before = connection.execute(
                "SELECT COUNT(*) FROM yolo_bbox_reviews WHERE detection_id=?",
                (self.detection_id,),
            ).fetchone()[0]

        target_class_id = self._select_class("location_bar")
        self.assertEqual(
            self.window.detection_list.currentItem().data(
                Qt.ItemDataRole.UserRole
            ),
            self.detection_id,
        )

        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()

        warning.assert_not_called()
        self.assertIn("saved", self.window.inspector_class_status.text().casefold())
        effective = self.database.effective_detection_state(self.proposal_id)
        self.assertEqual(
            (effective["class_id"], effective["class_name"]),
            (target_class_id, "location_bar"),
        )
        self.assertEqual(effective["bbox_xyxy"], [float(value) for value in self.bbox])

        with self.database.connect() as connection:
            original = connection.execute(
                """SELECT class_id,class_name,x1,y1,x2,y2
                   FROM yolo_detections WHERE id=?""",
                (self.detection_id,),
            ).fetchone()
            corrections = connection.execute(
                """SELECT id,original_snapshot_json,corrected_payload_json,
                          decision_type,final_state
                   FROM correction_records WHERE proposal_id=? ORDER BY id""",
                (self.proposal_id,),
            ).fetchall()
        self.assertEqual(
            tuple(original),
            (
                self.legacy_class_ids["location_bed"],
                "location_bed",
                *[float(value) for value in self.bbox],
            ),
        )
        self.assertEqual(len(corrections), 1)
        original_snapshot = json.loads(corrections[0]["original_snapshot_json"])
        corrected_payload = json.loads(corrections[0]["corrected_payload_json"])
        self.assertEqual(original_snapshot["yolo"]["class_name"], "location_bed")
        self.assertEqual(
            original_snapshot["yolo"]["class_id"],
            self.legacy_class_ids["location_bed"],
        )
        self.assertTrue(corrected_payload["class_correction"])
        self.assertFalse(corrected_payload["bbox_correction"])
        self.assertEqual(corrected_payload["yolo_annotation_class_name"], "location_bar")
        self.assertEqual(
            self.registry["classes"][target_class_id]["name"],
            "location_bar",
        )
        self.assertEqual(corrected_payload["yolo_annotation_class_id"], target_class_id)
        self.assertEqual(corrected_payload["bbox_xyxy"], [float(value) for value in self.bbox])
        self.assertEqual(corrections[0]["decision_type"], "corrected")
        self.assertEqual(corrections[0]["final_state"], "confirmed")
        with self.database.connect() as connection:
            bbox_review_count_after = connection.execute(
                "SELECT COUNT(*) FROM yolo_bbox_reviews WHERE detection_id=?",
                (self.detection_id,),
            ).fetchone()[0]
        self.assertEqual(bbox_review_count_after, bbox_review_count_before)

        reopened = Database(self.database.path)
        reopened.initialize()
        persisted = reopened.effective_detection_state(self.proposal_id)
        self.assertEqual(
            (persisted["class_id"], persisted["class_name"]),
            (target_class_id, "location_bar"),
        )
        self.assertEqual(persisted["bbox_xyxy"], [float(value) for value in self.bbox])
        with reopened.connect() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM correction_records WHERE proposal_id=?",
                    (self.proposal_id,),
                ).fetchone()[0],
                1,
            )

        refreshed = self.database.detections_for_source(self.source_id)
        selected = next(row for row in refreshed if row["id"] == self.detection_id)
        self.assertEqual(selected["class_name"], "location_bar")
        self.assertEqual(selected["original_class_name"], "location_bed")
        self.window._all_detection_boxes = refreshed
        self.window._refresh_professional_detection_view()
        self.app.processEvents()
        self.assertEqual(self.window.inspector_class_combo.currentData(), target_class_id)
        self.assertIn("location_bar", self.window.inspector_corrected.text())
        self.assertFalse(self.window.inspector_class_button.isEnabled())

        self.window.detection_list.setCurrentRow(-1)
        self.window.detection_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(self.window.inspector_class_combo.currentData(), target_class_id)
        self.assertIn(
            "location bar",
            self.window.detection_list.currentItem().text().casefold(),
        )

    def test_same_name_historical_class_requires_active_registry_correction(self):
        legacy_model = json.loads(
            LEGACY_MODEL_MANIFEST_PATH.read_text(encoding="utf-8")
        )["models"]["yolo"]
        historical_class_id = legacy_model["class_names"].index("boobs_cover_item")
        active_class_id = self.class_ids["boobs_cover_item"]
        self.assertNotEqual(historical_class_id, active_class_id)
        detection = self.database.record_yolo_detection(
            self.source_id,
            model_id="yolo",
            model_digest=legacy_model["file"]["sha256"],
            class_id=historical_class_id,
            class_name="boobs_cover_item",
            confidence=.9,
            bbox_xyxy=self.bbox,
        )
        detection_id = int(detection["detection_id"])
        proposal_id = int(detection["proposal_id"])
        self.window._all_detection_boxes = self.database.detections_for_source(self.source_id)
        self.window._refresh_professional_detection_view()
        index = next(
            index for index in range(self.window.detection_list.count())
            if self.window.detection_list.item(index).data(
                Qt.ItemDataRole.UserRole
            ) == detection_id
        )
        self.window.detection_list.setCurrentRow(index)
        self.app.processEvents()
        self.assertEqual(self.window.inspector_class_combo.currentData(), active_class_id)
        self.assertTrue(self.window.inspector_class_button.isEnabled())

        other_index = self.window.inspector_class_combo.findData(
            self.class_ids["location_bar"])
        self.window.inspector_class_combo.setCurrentIndex(other_index)
        self.app.processEvents()
        self.window.inspector_class_combo.setCurrentIndex(
            self.window.inspector_class_combo.findData(active_class_id))
        self.app.processEvents()
        self.assertTrue(self.window.inspector_class_button.isEnabled())
        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()
        warning.assert_not_called()

        effective = self.database.effective_detection_state(proposal_id)
        self.assertEqual(
            (effective["class_id"], effective["class_name"]),
            (active_class_id, "boobs_cover_item"),
        )
        self.assertEqual(effective["bbox_xyxy"], [float(value) for value in self.bbox])
        with self.database.connect() as connection:
            original = connection.execute(
                """SELECT class_id,class_name,model_id,model_digest,x1,y1,x2,y2
                   FROM yolo_detections WHERE id=?""",
                (detection_id,),
            ).fetchone()
            corrections = connection.execute(
                """SELECT original_snapshot_json,corrected_payload_json,decision_type
                   FROM correction_records WHERE proposal_id=? ORDER BY id""",
                (proposal_id,),
            ).fetchall()
        self.assertEqual(tuple(original), (
            historical_class_id, "boobs_cover_item", "yolo",
            legacy_model["file"]["sha256"], *map(float, self.bbox),
        ))
        self.assertEqual(len(corrections), 1)
        self.assertEqual(corrections[0]["decision_type"], "corrected")
        original_snapshot = json.loads(corrections[0]["original_snapshot_json"])["yolo"]
        corrected = json.loads(corrections[0]["corrected_payload_json"])
        self.assertEqual(original_snapshot["class_id"], historical_class_id)
        self.assertEqual(corrected["yolo_annotation_class_id"], active_class_id)
        self.assertTrue(corrected["class_correction"])
        self.assertFalse(corrected["bbox_correction"])
        self.assertEqual(corrected["bbox_xyxy"], [float(value) for value in self.bbox])
        self.assertFalse(self.window.inspector_class_button.isEnabled())

    def test_legacy_fullbody_swim_offers_only_swimsuit_and_bikini_targets(self):
        detection = self.database.record_yolo_detection(
            self.source_id, model_id="legacy_yolo_suggestion_only",
            model_digest="verified-legacy-fixture", class_id=24,
            class_name="fullbody_swim", confidence=.9, bbox_xyxy=self.bbox,
        )
        self.window._all_detection_boxes = self.database.detections_for_source(self.source_id)
        self.window._refresh_professional_detection_view()
        item_index = next(
            index for index in range(self.window.detection_list.count())
            if self.window.detection_list.item(index).data(Qt.ItemDataRole.UserRole)
            == detection["detection_id"]
        )
        self.window.detection_list.setCurrentRow(item_index)
        self.app.processEvents()
        options = {
            self.window.inspector_class_combo.itemData(index)
            for index in range(1, self.window.inspector_class_combo.count())
            if self.window.inspector_class_combo.itemData(index) is not None
        }
        self.assertEqual(options, {self.class_ids["fullbody_swimsuit"], self.class_ids["fullbody_bikini"]})
        self.window.inspector_class_combo.setCurrentIndex(
            self.window.inspector_class_combo.findData(self.class_ids["fullbody_bikini"]))
        self.app.processEvents()
        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()
        warning.assert_not_called()
        effective = self.database.effective_detection_state(detection["proposal_id"])
        self.assertEqual((effective["class_id"], effective["class_name"]),
                         (self.class_ids["fullbody_bikini"], "fullbody_bikini"))
        with self.database.connect() as connection:
            source = connection.execute(
                "SELECT class_id,class_name FROM yolo_detections WHERE id=?",
                (detection["detection_id"],),
            ).fetchone()
            correction = connection.execute(
                """SELECT original_snapshot_json,corrected_payload_json FROM correction_records
                   WHERE proposal_id=? ORDER BY id DESC LIMIT 1""",
                (detection["proposal_id"],),
            ).fetchone()
        self.assertEqual(tuple(source), (24, "fullbody_swim"))
        original_yolo = json.loads(correction["original_snapshot_json"])["yolo"]
        corrected_payload = json.loads(correction["corrected_payload_json"])
        self.assertEqual((original_yolo["class_id"], original_yolo["class_name"]),
                         (24, "fullbody_swim"))
        self.assertEqual((corrected_payload["yolo_annotation_class_id"],
                          corrected_payload["yolo_annotation_class_name"]),
                         (self.class_ids["fullbody_bikini"], "fullbody_bikini"))
        bundle = export_training_source_bundle(
            self.database, self.root / "legacy_swim_handoff")
        manifest = json.loads(Path(bundle["manifest"]).read_text(encoding="utf-8"))
        record = next(row for row in manifest["records"] if row["task"] == "yolo_detection")
        self.assertEqual(record["annotation"]["target_class_id"],
                         self.class_ids["fullbody_bikini"])
        self.assertEqual(record["labels"]["class_label"], "fullbody_bikini")

    def test_legacy_location_outdoor_requires_park_or_beach_choice(self):
        detection = self.database.record_yolo_detection(
            self.source_id, model_id="legacy_yolo_suggestion_only",
            model_digest="verified-legacy-fixture", class_id=17,
            class_name="location_outdoor", confidence=.9, bbox_xyxy=self.bbox,
        )
        self.window._all_detection_boxes = self.database.detections_for_source(self.source_id)
        self.window._refresh_professional_detection_view()
        item_index = next(
            index for index in range(self.window.detection_list.count())
            if self.window.detection_list.item(index).data(Qt.ItemDataRole.UserRole)
            == detection["detection_id"]
        )
        self.window.detection_list.setCurrentRow(item_index)
        self.app.processEvents()
        options = {
            self.window.inspector_class_combo.itemData(index)
            for index in range(1, self.window.inspector_class_combo.count())
            if self.window.inspector_class_combo.itemData(index) is not None
        }
        self.assertEqual(options, {self.class_ids["location_park"], self.class_ids["location_beach"]})
        self.window.inspector_class_combo.setCurrentIndex(
            self.window.inspector_class_combo.findData(self.class_ids["location_park"]))
        self.app.processEvents()
        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()
        warning.assert_not_called()
        effective = self.database.effective_detection_state(detection["proposal_id"])
        self.assertEqual((effective["class_id"], effective["class_name"]),
                         (self.class_ids["location_park"], "location_park"))
        with self.database.connect() as connection:
            source = connection.execute(
                "SELECT class_id,class_name FROM yolo_detections WHERE id=?",
                (detection["detection_id"],),
            ).fetchone()
        self.assertEqual(tuple(source), (17, "location_outdoor"))

    def test_legacy_fullbody_state_is_preserved_in_structured_correction_metadata(self):
        detection = self.database.record_yolo_detection(
            self.source_id, model_id="legacy_yolo_suggestion_only",
            model_digest="verified-legacy-fixture", class_id=29,
            class_name="fullbody_topless", confidence=.9, bbox_xyxy=self.bbox,
        )
        self.window._all_detection_boxes = self.database.detections_for_source(self.source_id)
        self.window._refresh_professional_detection_view()
        item_index = next(
            index for index in range(self.window.detection_list.count())
            if self.window.detection_list.item(index).data(Qt.ItemDataRole.UserRole)
            == detection["detection_id"]
        )
        self.window.detection_list.setCurrentRow(item_index)
        self.app.processEvents()
        self.assertEqual(
            {self.window.inspector_class_combo.itemData(index)
             for index in range(1, self.window.inspector_class_combo.count())
             if self.window.inspector_class_combo.itemData(index) is not None},
            {self.class_ids["fullbody_bare"]},
        )
        self.window.inspector_class_combo.setCurrentIndex(
            self.window.inspector_class_combo.findData(self.class_ids["fullbody_bare"]))
        self.app.processEvents()
        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()
        warning.assert_not_called()
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT corrected_payload_json FROM correction_records WHERE proposal_id=?",
                (detection["proposal_id"],),
            ).fetchone()
        corrected = json.loads(row["corrected_payload_json"])
        self.assertEqual(corrected["yolo_annotation_registry_id"], "newassetapp_yolo_detector_v1")
        self.assertEqual(corrected["yolo_annotation_class_name"], "fullbody_bare")
        self.assertEqual(corrected["legacy_yolo_source_class_id"], 29)
        self.assertEqual(corrected["legacy_yolo_source_class_name"], "fullbody_topless")
        self.assertEqual(corrected["legacy_fullbody_state"], "topless")

    def test_invalid_registry_class_shows_exact_error_and_keeps_correction_pending(self):
        self.window.inspector_class_combo.addItem("Invalid test class", 999)
        self.window.inspector_class_combo.setCurrentIndex(
            self.window.inspector_class_combo.count() - 1
        )
        self.app.processEvents()
        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()
        warning.assert_called_once()
        self.assertIn(
            "approved target YOLO registry",
            warning.call_args.args[2],
        )
        effective = self.database.effective_detection_state(self.proposal_id)
        self.assertEqual(
            (effective["class_id"], effective["class_name"]),
            (self.legacy_class_ids["location_bed"], "location_bed"),
        )
        with self.database.connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM correction_records WHERE proposal_id=?",
                (self.proposal_id,),
            ).fetchone()[0]
        self.assertEqual(count, 0)
        self.assertEqual(self.window.inspector_class_combo.currentData(), 999)

    def test_failed_correction_transaction_preserves_authoritative_annotation(self):
        with self.database.connect() as connection:
            connection.execute(
                f"""CREATE TRIGGER reject_fixture_correction
                    BEFORE INSERT ON correction_records
                    WHEN NEW.proposal_id={self.proposal_id}
                    BEGIN SELECT RAISE(ABORT, 'fixture correction transaction rejected'); END"""
            )
        self._select_class("location_bar")
        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()
        warning.assert_called_once()
        self.assertIn("fixture correction transaction rejected", warning.call_args.args[2])
        effective = self.database.effective_detection_state(self.proposal_id)
        self.assertEqual(
            (effective["class_id"], effective["class_name"]),
            (self.legacy_class_ids["location_bed"], "location_bed"),
        )
        self.assertEqual(effective["bbox_xyxy"], [float(value) for value in self.bbox])
        with self.database.connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM correction_records WHERE proposal_id=?",
                (self.proposal_id,),
            ).fetchone()[0]
        self.assertEqual(count, 0)
        self.assertEqual(self.window.inspector_class_combo.currentData(),
                         self.class_ids["location_bar"])
        self.assertTrue(self.window.inspector_class_button.isEnabled())
        self.assertEqual(self.window.inspector_class_status.text(), "")
        with self.database.connect() as connection:
            connection.execute("DROP TRIGGER reject_fixture_correction")
        with patch.object(QMessageBox, "warning") as warning:
            self.window.inspector_class_button.click()
            self.app.processEvents()
        warning.assert_not_called()
        retried = self.database.effective_detection_state(self.proposal_id)
        self.assertEqual(
            (retried["class_id"], retried["class_name"]),
            (self.class_ids["location_bar"], "location_bar"),
        )
        self.assertIn("saved", self.window.inspector_class_status.text().casefold())
