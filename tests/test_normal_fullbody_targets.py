from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.config import AppConfig
from app.core.database import Database
from normal_crop_test_support import register_successful_normal_export
from app.gui.main_window import MainWindow


class NormalFullbodyTargetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="normal_fullbody_targets_")
        self.root = Path(self.temp.name)
        self.source = self.root / "source.png"
        Image.new("RGB", (240, 320), "gray").save(self.source)
        self.database = Database(self.root / "app.sqlite3")
        self.database.initialize()
        self.source_id, _ = self.database.upsert_source_image({
            "path": str(self.source),
            "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
            "width": 240,
            "height": 320,
            "file_size": self.source.stat().st_size,
            "modified_ns": self.source.stat().st_mtime_ns,
        })

    def tearDown(self):
        self.temp.cleanup()

    def test_all_five_human_targets_confirm_and_preserve_broad_suggestion(self):
        targets = ("clothed", "topless", "bottomless", "bra", "panty")
        proposal_ids = []
        for index, target in enumerate(targets):
            detection = self.database.record_yolo_detection(
                self.source_id,
                model_id="disposable-fixture",
                model_digest="disposable-fullbody",
                class_id=13,
                class_name="fullbody_maid",
                confidence=.9,
                bbox_xyxy=[10, 10 + index * 2, 220, 310],
            )
            proposal_id = int(detection["proposal_id"])
            proposal_ids.append(proposal_id)
            self.database.record_cnn_prediction(
                int(detection["detection_id"]),
                model_id="disposable-fixture",
                model_digest="original-cnn-suggestion",
                class_name="fullbody_nude_states",
                confidence=.88,
            )
            legacy_state = target if target in {"clothed", "topless", "bottomless"} else "clothed"
            self.database.save_normal_crop_choice(
                proposal_id, "fullbody", main_tag="clothed",
                fullbody_state=legacy_state,
                corruption_cnn_target="conservative",
                subtags=[target] if target in {"topless", "bottomless", "bra", "panty"} else [],
            )
            self.database.ensure_active_detection_crop(int(detection["detection_id"]))
            self.database.confirm_normal_crop_human_tags(proposal_id)
            register_successful_normal_export(self.database, proposal_id)
            self.database.confirm_normal_crop_classification(proposal_id)

        rows = [row for row in self.database.current_training_examples(
            "unified_body_images_fullbody", task_head="fullbody")
                if int(row["proposal_id"]) in proposal_ids]
        self.assertEqual({row["class_label"] for row in rows}, set(targets))
        with self.database.connect() as connection:
            suggestion_rows = connection.execute(
                f"""SELECT proposal_id,suggestion_provenance_json
                    FROM training_examples
                    WHERE proposal_id IN ({','.join('?' for _ in proposal_ids)})
                      AND task_head='fullbody'""",
                proposal_ids,
            ).fetchall()
        self.assertEqual(len(suggestion_rows), len(targets))
        for row in suggestion_rows:
            provenance = json.loads(row["suggestion_provenance_json"])
            self.assertEqual(provenance["cnn"]["class_name"], "fullbody_nude_states")
            self.assertEqual(provenance["cnn"]["model_digest"], "original-cnn-suggestion")

    def test_fullbody_human_target_roundtrips_in_persistent_draft(self):
        detection = self.database.record_yolo_detection(
            self.source_id,
            model_id="disposable-fixture",
            model_digest="disposable-fullbody",
            class_id=13,
            class_name="fullbody_maid",
            confidence=.9,
            bbox_xyxy=[10, 10, 220, 310],
        )
        proposal_id = int(detection["proposal_id"])
        self.database.save_normal_processing_draft(proposal_id, {
            "category": "fullbody",
            "normal_main_tag": "clothed",
            "normal_fullbody_state": "clothed",
            "normal_subtags": ["panty"],
            "draft_schema_version": 1,
        })

        restored = self.database.load_normal_processing_draft(proposal_id)
        self.assertEqual(restored["normal_subtags"], ["panty"])
        self.assertEqual(restored["normal_fullbody_state"], "clothed")

    def test_missing_corruption_does_not_block_normal_gui_export_selection(self):
        detection = self.database.record_yolo_detection(
            self.source_id,
            model_id="disposable-fixture",
            model_digest="disposable-body",
            class_id=3,
            class_name="boobs",
            confidence=.9,
            bbox_xyxy=[20, 20, 220, 300],
        )
        proposal_id = int(detection["proposal_id"])
        self.database.ensure_active_detection_crop(int(detection["detection_id"]))

        window = MainWindow(AppConfig(), self.database)
        window.show()
        try:
            window.folder_edit.setText(str(self.root))
            window._refresh_normal_gallery()
            self.app.processEvents()
            item = next(
                window.normal_gallery.item(index)
                for index in range(window.normal_gallery.count())
                if int(window.normal_gallery.item(index).data(
                    Qt.ItemDataRole.UserRole)["id"]) == proposal_id
            )
            window.normal_gallery.setCurrentItem(item)
            self.app.processEvents()
            window.normal_assign_category.setCurrentIndex(
                window.normal_assign_category.findData("body_images"))
            self.app.processEvents()
            window.normal_body_tag.setCurrentIndex(window.normal_body_tag.findData("boobs"))
            self.app.processEvents()
            for index in range(window.normal_subtags.count()):
                subtag = window.normal_subtags.item(index)
                subtag.setSelected(subtag.data(Qt.ItemDataRole.UserRole) == "cum")
            window.normal_corruption_states.clearSelection()

            window._confirm_current_normal_crop()
            self.app.processEvents()

            confirmed_item = next(
                window.normal_gallery.item(index)
                for index in range(window.normal_gallery.count())
                if int(window.normal_gallery.item(index).data(
                    Qt.ItemDataRole.UserRole)["id"]) == proposal_id
            )
            row = confirmed_item.data(Qt.ItemDataRole.UserRole)
            self.assertTrue(row["normal_confirmed"])
            confirmed_item.setCheckState(Qt.Checked)
            self.app.processEvents()
            self.assertIn(proposal_id, window._normal_export_selected_ids)
        finally:
            window.close()
            self.app.processEvents()

    def test_gui_confirms_all_human_targets_restores_draft_and_keeps_cnn_provenance(self):
        targets = ("clothed", "topless", "bottomless", "bra", "panty")
        proposals = []
        for index, _target in enumerate(targets):
            detection = self.database.record_yolo_detection(
                self.source_id,
                model_id="disposable-fixture",
                model_digest="disposable-fullbody",
                class_id=13,
                class_name="fullbody_maid",
                confidence=.9,
                bbox_xyxy=[10, 10 + index * 2, 220, 310],
            )
            self.database.record_cnn_prediction(
                int(detection["detection_id"]),
                model_id="disposable-fixture",
                model_digest="original-cnn-suggestion",
                class_name="fullbody_nude_states",
                confidence=.88,
            )
            proposals.append(int(detection["proposal_id"]))

        window = MainWindow(AppConfig(), self.database)
        window.show()
        try:
            window.folder_edit.setText(str(self.root))
            window._refresh_normal_gallery()
            self.app.processEvents()
            items = {
                int(window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)["id"]):
                window.normal_gallery.item(index)
                for index in range(window.normal_gallery.count())
                if window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)
            }
            self.assertTrue(set(proposals).issubset(items))
            def current_item(proposal_id: int):
                return next(
                    window.normal_gallery.item(index)
                    for index in range(window.normal_gallery.count())
                    if (window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)
                        and int(window.normal_gallery.item(index).data(
                            Qt.ItemDataRole.UserRole)["id"]) == proposal_id)
                )

            first = items[proposals[0]]
            window.normal_gallery.setCurrentItem(first)
            self.app.processEvents()
            self.assertFalse(hasattr(window, "normal_fullbody_human_target"))
            self.assertIn("Human", window.normal_decision_state.text())

            for index in range(window.normal_subtags.count()):
                item = window.normal_subtags.item(index)
                item.setSelected(
                    item.data(Qt.ItemDataRole.UserRole) == "panty")
            window._flush_normal_draft_autosave()
            window.normal_gallery.setCurrentItem(current_item(proposals[1]))
            self.app.processEvents()
            window.normal_gallery.setCurrentItem(current_item(proposals[0]))
            self.app.processEvents()

            for proposal_id, target in zip(proposals, targets):
                item = current_item(proposal_id)
                window.normal_gallery.setCurrentItem(item)
                self.app.processEvents()
                for index in range(window.normal_subtags.count()):
                    subtag_item = window.normal_subtags.item(index)
                    subtag_item.setSelected(
                        subtag_item.data(Qt.ItemDataRole.UserRole) == target
                        if target in {"topless", "bottomless", "bra", "panty"}
                        else False)
                window.normal_body_tag.setCurrentIndex(
                    window.normal_body_tag.findData("clothed"))
                window.normal_corruption_states.clearSelection()
                for index in range(window.normal_corruption_states.count()):
                    corruption_item = window.normal_corruption_states.item(index)
                    if corruption_item.data(Qt.ItemDataRole.UserRole) == "conservative":
                        corruption_item.setSelected(True)
                self.app.processEvents()
                self.assertTrue(window.normal_apply_category_button.isEnabled())
                window._confirm_current_normal_crop()
                self.app.processEvents()

            self.assertEqual(self.database.current_training_examples(
                "unified_body_images_fullbody", task_head="fullbody"), [])
            for proposal_id in proposals:
                register_successful_normal_export(self.database, proposal_id)
                self.database.confirm_normal_crop_classification(proposal_id)

            rows = {int(row["id"]): row for row in self.database.normal_crop_records()}
            for proposal_id, target in zip(proposals, targets):
                self.assertTrue(rows[proposal_id]["normal_confirmed"])
                self.assertEqual(rows[proposal_id]["normal_fullbody_state"],
                                 target if target in {"clothed", "topless", "bottomless"} else "clothed")
            training_rows = [
                row for row in self.database.current_training_examples(
                    "unified_body_images_fullbody", task_head="fullbody")
                if int(row["proposal_id"]) in proposals
            ]
            self.assertEqual({row["class_label"] for row in training_rows}, set(targets))
            with self.database.connect() as connection:
                provenance_rows = connection.execute(
                    f"""SELECT proposal_id,suggestion_provenance_json
                        FROM training_examples
                        WHERE proposal_id IN ({','.join('?' for _ in proposals)})
                          AND task_head='fullbody'""",
                    proposals,
                ).fetchall()
            self.assertEqual(len(provenance_rows), len(targets))
            for row in provenance_rows:
                provenance = json.loads(row["suggestion_provenance_json"])
                self.assertEqual(provenance["cnn"]["class_name"], "fullbody_nude_states")
        finally:
            window.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
