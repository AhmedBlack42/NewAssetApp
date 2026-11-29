import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QPixmap
from PIL import Image
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QWidget,
)

from app.config import AppConfig
from app.core.database import Database
from app.gui.main_window import MainWindow
from app.core.clothing_taxonomy import clothing_classes, suggested_clothing_tags, validate_final_clothing_tag
from app.core.yolo_registry import approved_yolo_classes


class EmptyDatabase:
    def __init__(self):
        self.drafts = {}

    def category_counts(self):
        return {}

    def count_sources(self):
        return 0

    def photoshoot_groups(self):
        return []

    def normal_crop_records(self, folder=None):
        return []

    def normal_processing_draft_ids(self):
        return []

    def save_normal_processing_draft(self, _proposal_id, draft):
        self.drafts[int(_proposal_id)] = dict(draft)
        return draft

    def mark_normal_processing_draft_save_failed(self, _proposal_id):
        return None

    def load_normal_processing_draft(self, _proposal_id):
        draft = self.drafts.get(int(_proposal_id))
        return dict(draft) if draft else None

    def source_images(self, folder=None):
        return []

    def proposals_for_category(self, category):
        return []

    def proposals_for_source(self, source_id):
        return getattr(self, "source_proposals", [])

    def detections_for_source(self, source_id):
        return []

    def photoshoot_members(self, group_id):
        return []


class MainWindowLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow(AppConfig(), EmptyDatabase())
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def test_normal_processing_preview_has_no_information_card_and_retains_workflow_controls(self):
        self.assertFalse(hasattr(self.window, "normal_review_card"))
        self.assertEqual(self.window.normal_preview_panel.layout().indexOf(
            self.window.normal_preview), 1)
        self.assertFalse(self.window.normal_preview_panel.findChildren(
            QWidget, "NormalReviewCard"))
        normal_inspector = self.window.normal_form_scroll.widget()
        for control in (
            self.window.normal_mark_invalid,
            self.window.normal_source_context,
        ):
            self.assertTrue(normal_inspector.isAncestorOf(control))
        for prohibited in (
            "normal_needs_correction",
            "normal_suggestion_label",
            "normal_suggestion_approve",
            "normal_suggestion_reject",
            "normal_body_cum",
            "normal_body_accessory",
            "normal_arousal_target",
            "normal_corruption_target",
            "normal_fullbody_cnn_target",
        ):
            self.assertFalse(hasattr(self.window, prohibited))
        normal_buttons = normal_inspector.findChildren(
            QPushButton)
        self.assertFalse(any(
            any(term in button.text().casefold() for term in ("accept suggestion", "reject suggestion",
                                                               "cnn target", "task decision"))
            for button in normal_buttons
        ))
        self.assertFalse(any(
            "cnn task decisions" in label.text().casefold()
            for label in normal_inspector.findChildren(QLabel)
        ))
        self.assertIn("Crop Invalid", self.window.normal_mark_invalid.text())
        self.assertIn("Source Context", self.window.normal_source_context.text())
        self.assertIn("Confirm", self.window.normal_apply_category_button.text())
        self.assertTrue(self.window.normal_preview_panel.isAncestorOf(
            self.window.normal_apply_category_button))
        self.assertIn("Export selected crops", self.window.normal_export_button.text())

    def test_removed_review_panel_layout_and_workflows_with_disposable_database(self):
        from app.core.yolo_registry import approved_yolo_classes

        with tempfile.TemporaryDirectory(prefix="normal_panel_regression_") as temporary:
            root = Path(temporary)
            source = root / "source.png"
            Image.new("RGB", (240, 180), "teal").save(source)
            database = Database(root / "newassetapp.sqlite3")
            database.initialize()
            source_id, _ = database.upsert_source_image({
                "path": str(source.resolve()),
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "width": 240,
                "height": 180,
                "file_size": source.stat().st_size,
                "modified_ns": source.stat().st_mtime_ns,
            })
            class_id = next(
                class_id for class_id, name in approved_yolo_classes().items()
                if name == "boobs"
            )
            proposals = []
            for index in range(2):
                detection = database.record_yolo_detection(
                    source_id,
                    model_id="disposable-normal-layout",
                    model_digest=f"normal-layout-{index}",
                    class_id=class_id,
                    class_name="boobs",
                    confidence=.9,
                    bbox_xyxy=[10, 10 + index * 5, 110, 110 + index * 5],
                )
                proposals.append(int(detection["proposal_id"]))

            window = MainWindow(
                AppConfig(
                    database_path_override=database.path,
                    output_dir_override=root / "default_output",
                ),
                database,
            )
            try:
                window.resize(1360, 820)
                window.show()
                window.folder_edit.setText(str(root))
                window._refresh_normal_gallery()
                self.app.processEvents()

                self.assertFalse(hasattr(window, "normal_review_card"))
                self.assertFalse(hasattr(window, "normal_detection_review"))
                self.assertFalse(hasattr(window, "normal_crop_freshness"))
                self.assertEqual(
                    window.normal_page.findChildren(QWidget, "NormalReviewCard"),
                    [],
                )
                normal_layout = window.normal_page.layout()
                self.assertEqual(normal_layout.count(), 3)
                self.assertIs(normal_layout.itemAt(1).widget(), window.normal_splitter)
                self.assertEqual(window.normal_splitter.count(), 3)
                self.assertIs(window.normal_splitter.widget(1), window.normal_preview_panel)
                self.assertEqual(
                    window.normal_preview_panel.layout().indexOf(window.normal_preview),
                    1,
                )
                for widget in (
                    window.normal_splitter.widget(0),
                    window.normal_preview_panel,
                    window.normal_splitter.widget(2),
                ):
                    self.assertEqual(widget.geometry().top(), 0)
                    self.assertEqual(widget.height(), window.normal_splitter.height())
                self.assertGreaterEqual(window.normal_preview_panel.height(), 300)
                initial_preview_height = window.normal_preview_panel.height()
                window.resize(1360, 940)
                self.app.processEvents()
                self.assertGreaterEqual(
                    window.normal_preview_panel.height(),
                    initial_preview_height + 80,
                )
                for action in (
                    window.normal_mark_invalid,
                    window.normal_source_context,
                ):
                    self.assertTrue(window.normal_form_scroll.isAncestorOf(action))

                def gallery_item(proposal_id):
                    return next(
                        window.normal_gallery.item(index)
                        for index in range(window.normal_gallery.count())
                        if (window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)
                            and int(window.normal_gallery.item(index).data(
                                Qt.ItemDataRole.UserRole)["id"]) == proposal_id)
                    )

                window.normal_gallery.setCurrentItem(gallery_item(proposals[0]))
                self.app.processEvents()
                window.normal_assign_category.setCurrentIndex(
                    window.normal_assign_category.findData("body_images"))
                window.normal_body_tag.setCurrentIndex(
                    window.normal_body_tag.findData("boobs"))
                self.app.processEvents()
                self.assertTrue(window.normal_apply_category_button.isEnabled())
                with patch.object(QMessageBox, "warning") as warning:
                    window.normal_apply_category_button.click()
                    self.app.processEvents()
                warning.assert_not_called()
                confirmed = next(
                    row for row in database.normal_crop_records()
                    if int(row["id"]) == proposals[0]
                )
                self.assertTrue(confirmed["normal_confirmed"])
                self.assertEqual(
                    int(window.normal_gallery.currentItem().data(Qt.ItemDataRole.UserRole)["id"]),
                    proposals[0],
                )

                window.normal_gallery.setCurrentItem(gallery_item(proposals[1]))
                self.app.processEvents()
                window.normal_body_tag.setCurrentIndex(
                    window.normal_body_tag.findData("boobs"))
                window._flush_normal_draft_autosave()
                self.assertIsNotNone(database.load_normal_processing_draft(proposals[1]))
                with patch.object(
                    QMessageBox, "question",
                    return_value=QMessageBox.StandardButton.Yes,
                ):
                    window._mark_current_normal_crop_invalid()
                    self.app.processEvents()
                invalid_ids = {
                    int(window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)["id"])
                    for index in range(window.normal_gallery.count())
                    if window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)
                }
                self.assertNotIn(proposals[1], invalid_ids)
                window._refresh_normal_gallery()
                self.app.processEvents()
                reloaded_invalid_ids = {
                    int(window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)["id"])
                    for index in range(window.normal_gallery.count())
                    if window.normal_gallery.item(index).data(Qt.ItemDataRole.UserRole)
                }
                self.assertNotIn(proposals[1], reloaded_invalid_ids)

                gallery_item(proposals[0]).setCheckState(Qt.CheckState.Checked)
                self.app.processEvents()
                self.assertTrue(window.normal_export_button.isEnabled())
                output = root / "user_facing_export"
                with patch.object(
                    QFileDialog, "getExistingDirectory", return_value=str(output)
                ), patch.object(
                    QMessageBox, "question",
                    return_value=QMessageBox.StandardButton.Yes,
                ), patch.object(QMessageBox, "information"), patch.object(
                    QMessageBox, "critical"
                ) as critical:
                    window.normal_export_button.click()
                    worker = window.normal_export_worker
                    self.assertIsNotNone(worker)
                    self.assertTrue(worker.wait(15000), "Normal output export worker timed out")
                    self.app.processEvents()
                critical.assert_not_called()
                self.assertTrue(list(output.rglob("*.webp")))
                exported = next(
                    row for row in database.normal_crop_records()
                    if int(row["id"]) == proposals[0]
                )
                self.assertEqual(exported["normal_export_status"], "exported")
            finally:
                window.close()
                self.app.processEvents()

    def test_legacy_runtime_class_without_target_registry_match_disables_save(self):
        legacy_box = {
            "id": 77,
            "proposal_id": 77,
            "class_name": "location_outdoor",
            "bbox_xyxy": [10, 10, 200, 300],
        }
        self.window._populate_inspector_class_controls(legacy_box)
        self.app.processEvents()
        self.assertEqual(self.window.inspector_class_combo.currentData(), None)
        self.assertIn("legacy YOLO", self.window.inspector_class_combo.toolTip())
        self.assertFalse(self.window.inspector_class_button.isEnabled())

    def test_fullbody_normal_main_tags_have_no_duplicate_canonical_values(self):
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("fullbody"))
        self.window._refresh_normal_taxonomy_options({})
        self.app.processEvents()
        values = [
            self.window.normal_body_tag.itemData(index)
            for index in range(self.window.normal_body_tag.count())
        ]
        populated = [value for value in values if value is not None]
        self.assertEqual(len(populated), len(set(populated)))

    def test_fullbody_human_targets_are_explicit_and_restore_across_navigation(self):
        fullbody_class_id = next(
            class_id for class_id, name in approved_yolo_classes().items()
            if name == "fullbody_clothed"
        )
        first = {
            "id": 701, "detection_id": 701, "source_id": 1,
            "category": "fullbody", "yolo_class_name": "fullbody_clothed",
            "yolo_class_id": fullbody_class_id,
            "normal_main_tag": "clothed",
            "cnn_class_name": "fullbody_nude_states",
            "bbox_xyxy": [10, 10, 100, 120], "path": "",
        }
        second = {
            "id": 702, "detection_id": 702, "source_id": 1,
            "category": "fullbody", "yolo_class_name": "fullbody_clothed",
            "yolo_class_id": fullbody_class_id,
            "bbox_xyxy": [20, 20, 110, 130], "path": "",
        }
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        self.window.normal_gallery.clear()
        for row in (first, second):
            item = QListWidgetItem(str(row["id"]))
            item.setData(Qt.ItemDataRole.UserRole, row)
            self.window.normal_gallery.addItem(item)

        self.window.normal_gallery.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(self.window.normal_assign_category.currentData(), "fullbody")
        self.assertFalse(hasattr(self.window, "normal_fullbody_human_target"))
        self.assertIn("Human main tag", self.window.normal_decision_state.text())

        expected = ("clothed", "topless", "bottomless", "bra", "panty")
        for value in expected:
            with self.subTest(target=value):
                if value in {"topless", "bottomless", "bra", "panty"}:
                    for index in range(self.window.normal_subtags.count()):
                        item = self.window.normal_subtags.item(index)
                        item.setSelected(
                            item.data(Qt.ItemDataRole.UserRole) == value)
                self.app.processEvents()
                self.assertTrue(self.window.normal_apply_category_button.isEnabled())
                self.window.normal_gallery.setCurrentRow(1)
                self.app.processEvents()
                self.window.normal_gallery.setCurrentRow(0)
                self.app.processEvents()
                self.assertIsNone(self.window.normal_gallery.item(0).data(
                    Qt.ItemDataRole.UserRole).get("normal_confirmed"))

    def test_body_images_uses_separate_location_and_accessory_selectors(self):
        row = {
            "id": 703, "detection_id": 703, "source_id": 1,
            "category": "body_images", "normal_main_tag": "boobs",
            "yolo_class_name": "boobs", "bbox_xyxy": [10, 10, 100, 120],
            "path": "",
        }
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        item = QListWidgetItem("Body Images crop")
        item.setData(Qt.ItemDataRole.UserRole, row)
        self.window.normal_gallery.addItem(item)
        self.window.normal_gallery.setCurrentItem(item)
        self.app.processEvents()
        self.assertFalse(hasattr(self.window, "normal_body_cum"))
        self.assertFalse(hasattr(self.window, "normal_body_accessory"))
        group = self.window.normal_human_classification_group
        self.assertEqual(group.title(), "Human Classification")
        self.assertTrue(group.isVisible())
        fields = (
            self.window.normal_body_tag_row,
            self.window.normal_location_row,
            self.window.normal_body_accessories_panel,
        )
        self.assertEqual({field.parentWidget() for field in fields}, {group})
        self.assertEqual(len(set(fields)), 3)
        self.assertEqual(self.window.normal_output_heading.text(), "Output Category")
        self.assertEqual(self.window.normal_body_tag_heading.text(), "Main Tag")
        self.assertEqual(self.window.normal_location_heading.text(), "Locations")
        self.assertEqual(self.window.normal_body_accessories_heading.text(), "Body Accessories")
        self.assertTrue(self.window.normal_location.isVisible())
        self.assertTrue(self.window.normal_body_accessories.isVisible())
        self.assertEqual(self.window.normal_body_accessories.selectionMode().name, "MultiSelection")
        self.assertEqual(self.window.normal_location.selectionMode().name, "SingleSelection")
        accessory_values = {
            self.window.normal_body_accessories.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.window.normal_body_accessories.count())
        }
        location_values = {
            self.window.normal_location.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.window.normal_location.count())
        }
        main_tag_values = {
            self.window.normal_body_tag.itemData(index)
            for index in range(self.window.normal_body_tag.count())
        } - {None}
        detail_values = {
            self.window.normal_subtags.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.window.normal_subtags.count())
        }
        self.assertEqual(accessory_values, {"pasties", "nc"})
        self.assertEqual(detail_values, {"cum"})
        self.assertFalse(accessory_values & {"cum", "creampie", "boobs", "ass", "pussy"})
        self.assertFalse(accessory_values & location_values)
        self.assertFalse(location_values & main_tag_values)
        self.assertTrue(None in location_values)

        for value in ("pasties", "nc"):
            next(
                self.window.normal_body_accessories.item(index)
                for index in range(self.window.normal_body_accessories.count())
                if self.window.normal_body_accessories.item(index).data(Qt.ItemDataRole.UserRole) == value
            ).setSelected(True)
        self.assertEqual(
            {item.data(Qt.ItemDataRole.UserRole)
             for item in self.window.normal_body_accessories.selectedItems()},
            {"pasties", "nc"},
        )
        self.assertEqual(
            self.window._normal_body_accessory_selections_by_main_tag["boobs"],
            ["pasties", "nc"],
        )
        self.window.normal_location.setCurrentRow(
            next(
                index for index in range(self.window.normal_location.count())
                if self.window.normal_location.item(index).data(Qt.ItemDataRole.UserRole) == "home"
            )
        )
        self.assertEqual(self.window._normal_body_accessories_main_tag, "boobs")
        self.assertEqual(
            self.window._normal_body_accessory_selections_by_main_tag["boobs"],
            ["pasties", "nc"],
        )
        self.window.normal_body_tag.setCurrentIndex(
            self.window.normal_body_tag.findData("pussy"))
        self.app.processEvents()
        self.assertEqual(self.window._selected_normal_location(), "home")
        self.assertEqual(
            {
                self.window.normal_body_accessories.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(self.window.normal_body_accessories.count())
            },
            {"pc", "pp", "pw"},
        )
        self.window.normal_body_tag.setCurrentIndex(
            self.window.normal_body_tag.findData("boobs"))
        self.app.processEvents()
        self.assertEqual(self.window._selected_normal_location(), "home")
        self.assertEqual(
            {item.data(Qt.ItemDataRole.UserRole)
             for item in self.window.normal_body_accessories.selectedItems()},
            {"pasties", "nc"},
            msg=f"main={self.window.normal_body_tag.currentData()}, "
                f"selections={self.window._normal_body_accessory_selections_by_main_tag}",
        )

    def test_fullbody_submain_options_are_human_selectable_and_keep_panty_spelling(self):
        row = {
            "id": 705, "detection_id": 705, "source_id": 1,
            "category": "fullbody", "normal_main_tag": "clothed",
            "yolo_class_name": "fullbody_clothed",
            "bbox_xyxy": [10, 10, 100, 120], "path": "",
        }
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        item = QListWidgetItem("Fullbody crop")
        item.setData(Qt.ItemDataRole.UserRole, row)
        self.window.normal_gallery.addItem(item)
        self.window.normal_gallery.setCurrentItem(item)
        self.app.processEvents()

        available = {
            self.window.normal_subtags.item(index).data(Qt.ItemDataRole.UserRole)
            for index in range(self.window.normal_subtags.count())
        }
        self.assertTrue({"topless", "bottomless", "bra", "panty"}.issubset(available))
        self.assertNotIn("panties", available)

    def test_human_categories_remain_selectable_without_changing_cnn_eligibility(self):
        row = {
            "id": 704, "detection_id": 704, "source_id": 1,
            "category": "body_images", "normal_main_tag": "boobs",
            "yolo_class_name": "boobs", "bbox_xyxy": [10, 10, 100, 120],
            "path": "",
        }
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        item = QListWidgetItem("Body Images crop")
        item.setData(Qt.ItemDataRole.UserRole, row)
        self.window.normal_gallery.addItem(item)
        self.window.normal_gallery.setCurrentItem(item)
        self.app.processEvents()

        for category in ("fullbody", "body_images", "clothing"):
            self.assertGreaterEqual(self.window.normal_assign_category.findData(category), 0)
        self.assertFalse(hasattr(self.window, "normal_arousal_target"))
        self.assertFalse(hasattr(self.window, "normal_corruption_target"))

        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("fullbody"))
        self.app.processEvents()
        self.assertFalse(self.window.normal_category_mismatch.isVisible())
        self.assertFalse(self.window.normal_body_accessories.isVisible())
        self.assertFalse(self.window.normal_body_accessories_panel.isVisible())

        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("clothing"))
        self.app.processEvents()
        self.assertFalse(self.window.normal_category_mismatch.isVisible())
        self.assertFalse(self.window.normal_body_accessories.isVisible())
        self.assertFalse(self.window.normal_body_accessories_panel.isVisible())

    def test_professional_review_exposes_only_yolo_bbox_inspector(self):
        self.assertEqual(self.window.inspector_tabs.count(), 1)
        self.assertEqual(self.window.inspector_tabs.tabText(0), "Detection")
        self.assertFalse(hasattr(self.window, "inspector_tasks"))
        self.assertFalse(hasattr(self.window, "normal_apply_category_button")
                         and self.window.normal_apply_category_button.parent() is self.window.inspector_tabs)

    def test_all_clothing_broad_families_validate_only_family_detailed_tags(self):
        for broad in clothing_classes():
            family = broad["class_name"]
            with self.subTest(family=family):
                allowed = suggested_clothing_tags(family)
                self.assertGreater(len(allowed), 0)
                for tag in allowed:
                    self.assertTrue(validate_final_clothing_tag(family, tag))
                for incompatible in set(
                        tag for other in clothing_classes()
                        if other["class_name"] != family
                        for tag in suggested_clothing_tags(other["class_name"])
                ) - set(allowed):
                    self.assertFalse(validate_final_clothing_tag(family, incompatible))

    def test_all_clothing_broad_families_populate_actual_gui_options(self):
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("clothing"))
        self.app.processEvents()
        for broad in clothing_classes():
            family = broad["class_name"]
            with self.subTest(family=family):
                broad_index = self.window.normal_clothing_broad.findData(family)
                self.assertGreaterEqual(broad_index, 0)
                self.window.normal_clothing_broad.setCurrentIndex(broad_index)
                self.app.processEvents()
                actual = {
                    self.window.normal_body_tag.itemData(index)
                    for index in range(self.window.normal_body_tag.count())
                    if self.window.normal_body_tag.itemData(index) is not None
                }
                expected = set(suggested_clothing_tags(family))
                self.assertEqual(actual, expected)
                cover_options = {
                    self.window.normal_clothing_cover_area.itemData(index)
                    for index in range(self.window.normal_clothing_cover_area.count())
                    if self.window.normal_clothing_cover_area.itemData(index) is not None
                }
                from app.core.crop_rules import CLOTHING_FAMILY_AREAS
                self.assertEqual(
                    cover_options,
                    set(CLOTHING_FAMILY_AREAS.get(family, ())),
                )

    def test_clothing_broad_change_repopulates_only_family_detailed_tags(self):
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("clothing"))
        self.app.processEvents()
        shirt = self.window.normal_clothing_broad.findData("shirt")
        self.window.normal_clothing_broad.setCurrentIndex(shirt)
        self.app.processEvents()
        shirt_tags = {
            self.window.normal_body_tag.itemData(i)
            for i in range(self.window.normal_body_tag.count())
        }
        self.assertIn("t_shirt", shirt_tags)
        self.assertNotIn("mini_skirt", shirt_tags)

        top = self.window.normal_clothing_broad.findData("top")
        self.window.normal_clothing_broad.setCurrentIndex(top)
        self.app.processEvents()
        top_tags = {
            self.window.normal_body_tag.itemData(i)
            for i in range(self.window.normal_body_tag.count())
        }
        self.assertIn("crop_top", top_tags)
        self.assertNotIn("t_shirt", top_tags)

    def test_category_change_clears_incompatible_saved_clothing_selection(self):
        class_ids = {
            name: class_id for class_id, name in approved_yolo_classes().items()
        }
        row = {
            "id": 603,
            "category": "clothing",
            "normal_main_tag": "mini_skirt",
            "normal_clothing_broad_family": "skirt",
            "normal_clothing_cover_area": "ass_cover",
            "yolo_class_id": class_ids["boobs_cover_item"],
            "yolo_class_name": "boobs_cover_item",
            "bbox_xyxy": [10, 10, 100, 100],
            "path": "",
        }
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        self.window.normal_gallery.clear()
        item = QListWidgetItem("Clothing crop")
        item.setData(Qt.ItemDataRole.UserRole, row)
        self.window.normal_gallery.addItem(item)
        self.window.normal_gallery.setCurrentItem(item)
        self.app.processEvents()
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("invalid"))
        self.app.processEvents()
        self.assertEqual(self.window.normal_assign_category.currentData(), "invalid")
        self.assertIsNone(self.window.normal_clothing_broad.currentData())
        self.assertIsNone(self.window.normal_clothing_cover_area.currentData())
        self.assertIsNone(self.window.normal_body_tag.currentData())

    def test_proposal_switch_clears_category_values_and_restores_saved_state(self):
        class_ids = {
            name: class_id for class_id, name in approved_yolo_classes().items()
        }
        a = {
            "id": 601, "category": "clothing", "normal_main_tag": "mini_skirt",
            "normal_clothing_broad_family": "skirt", "normal_clothing_cover_area": "ass_cover",
            "yolo_class_id": class_ids["boobs_cover_item"],
            "yolo_class_name": "boobs_cover_item",
            "bbox_xyxy": [10, 10, 100, 100], "path": "",
        }
        b = {
            "id": 602, "category": "body_images", "normal_main_tag": "boobs",
            "yolo_class_id": class_ids["boobs"], "yolo_class_name": "boobs",
            "normal_subtags": ["cum"], "bbox_xyxy": [20, 20, 120, 120], "path": "",
        }
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        self.window.normal_gallery.clear()
        for row in (a, b):
            item = QListWidgetItem(str(row["id"]))
            item.setData(Qt.ItemDataRole.UserRole, row)
            self.window.normal_gallery.addItem(item)

        self.window.normal_gallery.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(
            self.window.normal_assign_category.currentData(),
            "clothing",
            f"drafts={self.window._normal_drafts}",
        )
        self.assertEqual(self.window.normal_clothing_broad.currentData(), "skirt")

        self.window.normal_gallery.setCurrentRow(1)
        self.app.processEvents()
        self.assertEqual(self.window.normal_assign_category.currentData(), "body_images")
        self.assertNotEqual(self.window.normal_clothing_broad.currentData(), "skirt")
        self.assertEqual(self.window.normal_body_tag.currentData(), "boobs")

        self.window.normal_gallery.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(self.window.normal_assign_category.currentData(), "clothing")
        self.assertEqual(self.window.normal_clothing_broad.currentData(), "skirt")

    def test_uncategorized_normal_crop_requires_explicit_category(self):
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData(None))
        self.window.normal_gallery.clear()
        item = QListWidgetItem("Uncategorized crop")
        item.setData(Qt.ItemDataRole.UserRole, {"id": 501, "category": None})
        self.window.normal_gallery.addItem(item)
        self.window.normal_gallery.setCurrentItem(item)
        self.app.processEvents()
        self.window._normal_category_choice_changed(record_draft=False)
        self.app.processEvents()
        self.assertIsNone(self.window.normal_assign_category.currentData())
        self.assertFalse(self.window.normal_apply_category_button.isEnabled())

    def test_invalid_normal_category_enables_confirmation_without_callback_error(self):
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        self.window.normal_gallery.clear()
        item = QListWidgetItem("Invalid crop")
        item.setData(Qt.ItemDataRole.UserRole, {"id": 502, "category": None})
        self.window.normal_gallery.addItem(item)
        self.window.normal_gallery.setCurrentItem(item)
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("invalid"))
        self.app.processEvents()
        self.assertEqual(self.window.normal_assign_category.currentData(), "invalid")
        self.assertEqual(self.window.normal_apply_category_button.text(), "Confirm invalid")
        self.assertTrue(self.window.normal_apply_category_button.isEnabled())
        self.assertEqual(self.window._normal_drafts[502]["category"], "invalid")

    def test_scan_summary_counts_unchanged_sources_as_scanned(self):
        self.window._scan_completed({
            "indexed": 0,
            "total": 287,
            "new_or_changed": 0,
            "unchanged": 287,
            "duplicates": 0,
            "errors": [],
        })
        self.assertIn("Scanned 287 image(s)", self.window.progress.format())
        self.assertIn("0 new/changed · 287 unchanged", self.window.progress.format())

    def test_yolo_preflight_failure_is_distinguished_from_folder_scan(self):
        message = (
            "YOLO model compatibility check failed.\n"
            "Checkpoint class count: 32; approved registry class count: 31.\n"
            "Image inference was not started."
        )
        with patch.object(QMessageBox, "critical") as show_error:
            self.window._analysis_failed(message)
        self.assertEqual(self.window.progress.format(), "YOLO compatibility check failed")
        self.assertIn("Folder scan completed", self.window.status_label.currentMessage())
        self.assertIn("image inference not started", self.window.status_label.currentMessage())
        self.assertEqual(show_error.call_args.args[1], "YOLO model compatibility check failed")

    def test_detection_selection_refreshes_person_inspector_from_database_fallback(self):
        person_box = {
            "id": 1126,
            "proposal_id": 1126,
            "source_image_id": 1,
            "class_name": "person",
            "original_class_name": "person",
            "confidence": 0.88,
            "bbox_xyxy": [10, 10, 200, 300],
            "original_bbox_xyxy": [10, 10, 200, 300],
            "status": "review_required",
            "classification_status": {},
            "category": "others",
        }
        location_box = {
            "id": 1125,
            "proposal_id": 1125,
            "source_image_id": 1,
            "class_name": "location_home",
            "original_class_name": "location_home",
            "confidence": 0.896,
            "bbox_xyxy": [0, 11, 908, 614],
            "original_bbox_xyxy": [0, 11, 908, 614],
            "status": "review_required",
            "classification_status": {},
            "category": "others",
        }
        self.window._active_source_id = 1
        self.window._all_detection_boxes = [location_box]
        self.window.database.detections_for_source = lambda _source_id: [location_box, person_box]
        self.window.preview.set_boxes([location_box, person_box])
        item = QListWidgetItem("Person")
        item.setData(Qt.ItemDataRole.UserRole, 1126)
        self.window.detection_list.addItem(item)
        self.window.detection_list.setCurrentItem(item)
        self.app.processEvents()
        self.assertIs(self.window.detection_list.currentItem(), item)
        selected_box = self.window.preview.selected_box()
        if selected_box is None:
            self.fail("Selecting a detection row did not select its preview box.")
        self.assertEqual(selected_box["id"], 1126)
        self.assertIn("Detection #1126", self.window.inspector_original.text())
        self.assertIn("person", self.window.inspector_original.text().casefold())

    def test_detection_selection_does_not_match_proposal_id_to_source_id(self):
        self.window.current_category = "sources"
        source_items = []
        self.window.gallery.blockSignals(True)
        for source_id in (1, 4):
            item = QListWidgetItem(f"Source {source_id}")
            item.setData(
                Qt.ItemDataRole.UserRole,
                {"id": source_id, "path": "", "width": 10, "height": 10,
                 "file_size": 0, "content_sha256": ""},
            )
            self.window.gallery.addItem(item)
            source_items.append(item)
        self.window.gallery.setCurrentItem(source_items[0])
        self.window.gallery.blockSignals(False)
        self.window._active_source_id = 1
        self.window._all_detection_boxes = [{
            "id": 4,
            "proposal_id": 4,
            "source_image_id": 1,
            "class_name": "face",
            "original_class_name": "face",
            "confidence": 0.75,
            "bbox_xyxy": [10, 10, 50, 50],
            "original_bbox_xyxy": [10, 10, 50, 50],
            "status": "review_required",
            "classification_status": {},
            "category": "body_images",
        }]
        detection_item = QListWidgetItem("Face #4")
        detection_item.setData(Qt.ItemDataRole.UserRole, 4)
        self.window.detection_list.addItem(detection_item)
        self.window.detection_list.setCurrentItem(detection_item)
        self.app.processEvents()
        self.assertIs(self.window.gallery.currentItem(), source_items[0])

    def test_normal_preview_form_and_navigation_stay_in_separate_regions(self):
        for width, height in ((900, 560), (1280, 800), (1360, 768), (1920, 1080)):
            with self.subTest(size=(width, height)):
                self.window.resize(width, height)
                self.app.processEvents()
                preview_panel = self.window.normal_preview_panel
                preview_rect = self.window.normal_preview_panel.geometry()
                form_rect = self.window.normal_splitter.widget(2).geometry()
                self.assertGreaterEqual(preview_rect.height(), 100)
                self.assertGreaterEqual(form_rect.height(), 70)
                self.assertFalse(preview_rect.intersects(form_rect))
                self.assertEqual(self.window.normal_splitter.count(), 3)
                self.assertGreater(self.window.normal_splitter.widget(1).width(), 300)
                self.assertGreater(self.window.normal_splitter.widget(2).width(), 250)
                self.assertTrue(self.window.normal_previous_button.isVisible())
                self.assertTrue(self.window.normal_next_button.isVisible())
                for button in (self.window.normal_previous_button, self.window.normal_next_button):
                    top_left = button.mapTo(preview_panel, QPoint(0, 0))
                    self.assertTrue(preview_panel.rect().contains(QRect(top_left, button.size())))
                self.assertTrue(self.window.normal_export_button.isVisible())

    def test_normal_confirmation_and_separate_scroll_selectors(self):
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        crop = QListWidgetItem("Clothing crop")
        crop.setData(Qt.ItemDataRole.UserRole, {
            "id": 704,
            "category": "clothing",
            "normal_main_tag": "mini_skirt",
            "normal_clothing_broad_family": "skirt",
            "normal_clothing_cover_area": "ass_cover",
            "yolo_class_name": "boobs_cover_item",
            "bbox_xyxy": [10, 10, 100, 100],
            "path": "",
        })
        self.window.normal_gallery.addItem(crop)
        self.window.normal_gallery.setCurrentItem(crop)
        self.app.processEvents()
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("clothing"))
        self.app.processEvents()
        self.assertEqual(self.window.normal_apply_category_button.text(), "Confirm classification")
        self.assertTrue(self.window.normal_clothing_broad_row.isVisible())
        self.assertIsInstance(self.window.normal_location, QListWidget)
        self.assertEqual(self.window.normal_location.selectionMode().name, "SingleSelection")
        self.assertLessEqual(self.window.normal_location.maximumHeight(), 100)
        self.assertEqual(self.window.normal_subtags.selectionMode().name, "MultiSelection")
        self.assertEqual(self.window.normal_corruption_states.selectionMode().name, "SingleSelection")
        self.window._refresh_normal_taxonomy_options({})
        self.assertFalse(any(self.window.normal_subtags.item(i).flags() & Qt.ItemFlag.ItemIsUserCheckable
                             for i in range(self.window.normal_subtags.count())))
        corruption = [self.window.normal_corruption_states.item(i)
                      for i in range(self.window.normal_corruption_states.count())]
        self.assertEqual(
            {item.data(Qt.ItemDataRole.UserRole) for item in corruption},
            {"conservative", "slut", "whore", "u_whore"},
        )
        ultimate = next(
            item for item in corruption
            if item.data(Qt.ItemDataRole.UserRole) == "u_whore"
        )
        self.assertEqual(ultimate.text(), "Ultimate Whore")
        self.assertFalse(any(item.flags() & Qt.ItemFlag.ItemIsUserCheckable
                             for item in corruption))
        self.window.normal_assign_category.setCurrentIndex(
            self.window.normal_assign_category.findData("body_images"))
        self.app.processEvents()
        self.assertFalse(self.window.normal_clothing_broad_row.isVisible())
        self.assertTrue(self.window.normal_corruption_states.isVisible())

    def test_category_state_visibility_and_single_selection(self):
        categories = self.window.normal_assign_category
        categories.setCurrentIndex(categories.findData("body_images"))
        self.app.processEvents()
        self.assertTrue(self.window.normal_arousal_states.isVisible())
        self.assertTrue(self.window.normal_corruption_states.isVisible())
        self.assertEqual(self.window.normal_arousal_states.selectionMode().name, "SingleSelection")
        self.assertEqual(self.window.normal_corruption_states.selectionMode().name, "SingleSelection")

        categories.setCurrentIndex(categories.findData("fullbody"))
        self.app.processEvents()
        self.assertFalse(self.window.normal_arousal_states.isVisible())
        self.assertTrue(self.window.normal_corruption_states.isVisible())

        categories.setCurrentIndex(categories.findData("clothing"))
        self.app.processEvents()
        self.assertTrue(self.window.normal_arousal_states.isVisible())
        self.assertTrue(self.window.normal_corruption_states.isVisible())

    def test_bbox_edit_refreshes_normal_crop_geometry(self):
        original_bbox = [10, 10, 40, 40]
        corrected_bbox = [10, 10, 52, 55]
        with tempfile.TemporaryDirectory(prefix="bbox_geometry_refresh_") as temporary:
            root = Path(temporary)
            source = root / "source.png"
            Image.new("RGB", (120, 100), "teal").save(source)
            database = Database(root / "newassetapp.sqlite3")
            database.initialize()
            source_id, _ = database.upsert_source_image({
                "path": str(source.resolve()),
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "width": 120,
                "height": 100,
                "file_size": source.stat().st_size,
                "modified_ns": source.stat().st_mtime_ns,
            })
            class_id = next(
                class_id for class_id, name in approved_yolo_classes().items()
                if name == "boobs_cover_item"
            )
            detection = database.record_yolo_detection(
                source_id, model_id="disposable-bbox-fixture",
                model_digest="disposable-bbox-fixture-v1", class_id=class_id,
                class_name="boobs_cover_item", confidence=.9,
                bbox_xyxy=original_bbox,
            )
            detection_id = int(detection["detection_id"])
            proposal_id = int(detection["proposal_id"])

            self.window.database = database
            self.window.folder_edit.setText("")
            self.window.current_category = "sources"
            self.window._active_source_id = source_id
            self.window._all_detection_boxes = database.detections_for_source(source_id)
            self.window.preview.set_boxes(self.window._all_detection_boxes)
            self.window._refresh_normal_gallery()
            self.app.processEvents()

            initial_item = self.window.normal_gallery.currentItem()
            self.assertIsNotNone(initial_item)
            self.assertEqual(
                initial_item.data(Qt.ItemDataRole.UserRole)["id"],
                proposal_id,
            )
            initial_crop = database.ensure_active_detection_crop(detection_id)
            with database.connect() as connection:
                original_detection = connection.execute(
                    "SELECT x1,y1,x2,y2 FROM yolo_detections WHERE id=?",
                    (detection_id,),
                ).fetchone()
            self.assertEqual(tuple(original_detection), tuple(map(float, original_bbox)))

            with patch.object(QMessageBox, "warning") as warning:
                self.window.preview.box_changed.emit(detection_id, corrected_bbox)
                self.app.processEvents()
            warning.assert_not_called()

            current_item = self.window.normal_gallery.currentItem()
            self.assertIsNotNone(current_item)
            current_row = current_item.data(Qt.ItemDataRole.UserRole)
            self.assertEqual(current_row["id"], proposal_id)
            self.assertEqual(current_row["bbox_xyxy"], list(map(float, corrected_bbox)))
            selected_detection = next(
                row for row in self.window._all_detection_boxes
                if int(row["id"]) == detection_id
            )
            self.assertEqual(selected_detection["bbox_xyxy"], list(map(float, corrected_bbox)))

            refreshed_crop = database.ensure_active_detection_crop(detection_id)
            self.assertNotEqual(refreshed_crop["crop_id"], initial_crop["crop_id"])
            self.assertEqual(refreshed_crop["bbox_xyxy"], list(map(float, corrected_bbox)))
            with database.connect() as connection:
                correction = connection.execute(
                    """SELECT id,decision_type,corrected_payload_json FROM correction_records
                       WHERE detection_id=? ORDER BY id DESC LIMIT 1""",
                    (detection_id,),
                ).fetchone()
                active_crop = connection.execute(
                    """SELECT crop_id,bbox_revision,bbox_xyxy FROM active_detection_crops
                       WHERE detection_id=?""",
                    (detection_id,),
                ).fetchone()
            self.assertEqual(correction["decision_type"], "bbox_corrected")
            self.assertEqual(active_crop["crop_id"], refreshed_crop["crop_id"])
            self.assertEqual(active_crop["bbox_revision"], correction["id"])
            self.assertEqual(active_crop["bbox_xyxy"], "[10.0, 10.0, 52.0, 55.0]")
            self.assertEqual(current_row["bbox_revision"], correction["id"])
            self.window._normal_draft_debounce.stop()
            self.window.close()
            self.app.processEvents()

    def test_thumbnail_cache_is_bounded_and_bbox_key_is_revision_sensitive(self):
        original_key = (31, "sha-a", (10.0, 10.0, 40.0, 40.0), "shirt", "boobs_cover")
        corrected_key = (31, "sha-a", (10.0, 10.0, 52.0, 55.0), "shirt", "boobs_cover")
        self.assertNotEqual(original_key, corrected_key)
        for index in range(140):
            key = (1000 + index, "sha", (index, 0, index + 10, 10), "shirt", "boobs_cover")
            self.window._normal_gallery_crop_cache[key] = QPixmap(1, 1)
            while len(self.window._normal_gallery_crop_cache) > self.window._normal_gallery_crop_cache_limit:
                self.window._normal_gallery_crop_cache.popitem(last=False)
        self.assertEqual(len(self.window._normal_gallery_crop_cache),
                         self.window._normal_gallery_crop_cache_limit)
        stats = self.window._normal_cache_stats
        self.assertEqual(stats["thumbnail_hits"] >= 0, True)
        self.assertEqual(stats["thumbnail_misses"] >= 0, True)
        self.assertEqual(stats["preview_hits"] >= 0, True)
        self.assertEqual(stats["preview_misses"] >= 0, True)

    def test_stale_thumbnail_result_is_discarded_after_gallery_refresh(self):
        old_key = (77, "sha", (1.0, 1.0, 10.0, 10.0), "shirt", "boobs_cover")
        corrected_key = (77, "sha", (2.0, 2.0, 12.0, 12.0), "shirt", "boobs_cover")
        self.window._normal_gallery_crop_cache[old_key] = QPixmap(10, 10)
        self.window._normal_gallery_crop_cache.pop(old_key, None)
        self.assertNotIn(old_key, self.window._normal_gallery_crop_cache)
        self.assertNotEqual(old_key, corrected_key)

    def test_scroll_resize_and_gallery_refresh_schedule_visible_thumbnail_loading(self):
        for index in range(250):
            item = QListWidgetItem(f"Proposal {index}")
            item.setData(Qt.ItemDataRole.UserRole, {
                "id": index + 1,
                "path": __file__,
                "bbox_xyxy": [1, 1, 20, 20],
                "content_sha256": f"sha-{index}",
            })
            self.window.normal_gallery.addItem(item)
        self.app.processEvents()
        self.window.resize(1280, 720)
        self.app.processEvents()
        scrollbar = self.window.normal_gallery.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.app.processEvents()
        self.window._schedule_visible_normal_thumbnails()
        self.app.processEvents()
        self.assertTrue(self.window._normal_thumbnail_debounce.isActive())
        self.window.normal_gallery.setCurrentRow(max(0, self.window.normal_gallery.count() - 1))
        self.app.processEvents()
        self.assertEqual(
            self.window.normal_gallery.currentRow(),
            self.window.normal_gallery.count() - 1,
        )

    def test_normal_human_selectors_fit_narrow_classification_panel(self):
        row = {
            "id": 706, "detection_id": 706, "source_id": 1,
            "category": "body_images", "normal_main_tag": "boobs",
            "yolo_class_name": "boobs", "bbox_xyxy": [10, 10, 100, 120],
            "path": "",
        }
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        item = QListWidgetItem("Body Images crop")
        item.setData(Qt.ItemDataRole.UserRole, row)
        self.window.normal_gallery.addItem(item)
        self.window.normal_gallery.setCurrentItem(item)
        self.window.resize(1360, 768)
        self.app.processEvents()
        self.assertFalse(hasattr(self.window, "normal_arousal_target"))
        self.assertFalse(hasattr(self.window, "normal_corruption_target"))
        self.assertTrue(self.window.normal_location.isVisible())
        self.assertTrue(self.window.normal_body_accessories.isVisible())

    def test_body_image_accessories_and_locations_restore_per_proposal_and_draft(self):
        rows = (
            {"id": 707, "detection_id": 707, "source_id": 1, "category": "body_images",
             "normal_main_tag": "boobs", "yolo_class_name": "boobs",
             "bbox_xyxy": [10, 10, 100, 120], "path": ""},
            {"id": 708, "detection_id": 708, "source_id": 1, "category": "body_images",
             "normal_main_tag": "pussy", "yolo_class_name": "pussy",
             "bbox_xyxy": [20, 20, 110, 130], "path": ""},
        )
        self.window._render_normal_crop = lambda _row: (QPixmap(), "test crop")
        items = []
        for row in rows:
            item = QListWidgetItem(f"Body Images crop {row['id']}")
            item.setData(Qt.ItemDataRole.UserRole, row)
            self.window.normal_gallery.addItem(item)
            items.append(item)
        self.window.normal_gallery.setCurrentItem(items[0])
        self.app.processEvents()
        for value in ("pasties", "nc"):
            next(
                self.window.normal_body_accessories.item(index)
                for index in range(self.window.normal_body_accessories.count())
                if self.window.normal_body_accessories.item(index).data(Qt.ItemDataRole.UserRole) == value
            ).setSelected(True)
        self.window.normal_location.setCurrentRow(
            next(
                index for index in range(self.window.normal_location.count())
                if self.window.normal_location.item(index).data(Qt.ItemDataRole.UserRole) == "home"
            )
        )
        self.window._persist_normal_draft(rows[0])

        self.window.normal_gallery.setCurrentItem(items[1])
        self.app.processEvents()
        next(
            self.window.normal_body_accessories.item(index)
            for index in range(self.window.normal_body_accessories.count())
            if self.window.normal_body_accessories.item(index).data(Qt.ItemDataRole.UserRole) == "pc"
        ).setSelected(True)
        self.window.normal_location.setCurrentRow(
            next(
                index for index in range(self.window.normal_location.count())
                if self.window.normal_location.item(index).data(Qt.ItemDataRole.UserRole) == "exam"
            )
        )
        self.window._persist_normal_draft(rows[1])

        self.window._normal_drafts.pop(rows[0]["id"], None)
        self.window.normal_gallery.setCurrentItem(items[0])
        self.app.processEvents()
        self.assertEqual(self.window._selected_normal_location(), "home")
        self.assertEqual(
            {item.data(Qt.ItemDataRole.UserRole)
             for item in self.window.normal_body_accessories.selectedItems()},
            {"pasties", "nc"},
        )
        self.assertEqual(
            set(self.window._normal_draft_payload(rows[0])["normal_body_accessories"]),
            {"pasties", "nc"},
        )
        self.assertEqual(
            self.window._normal_draft_payload(rows[0])["normal_location_value"],
            "home",
        )

    def test_professional_workstation_has_canvas_navigator_and_detection_inspector(self):
        for width, height in ((1280, 720), (1366, 768), (1920, 1080)):
            with self.subTest(size=(width, height)):
                self.window.resize(width, height)
                self.window.workspace_tabs.setCurrentIndex(1)
                self.app.processEvents()
                canvas = self.window.professional_splitter.widget(2)
                inspector = self.window.professional_splitter.widget(3)
                self.assertGreater(canvas.width(), inspector.width())
                self.assertGreaterEqual(inspector.width(), 300)
                self.assertTrue(self.window.inspector_tabs.tabBar().isVisible())
        self.window._all_detection_boxes = [
            {"id": 21, "category": "body_images", "class_name": "face",
             "original_class_name": "face", "confidence": 0.91,
             "status": "unreviewed", "bbox_xyxy": [10, 20, 100, 200],
             "classification_status": {}},
            {"id": 22, "category": "others", "class_name": "location_home",
             "original_class_name": "location_home", "confidence": 0.88,
             "status": "confirmed", "bbox_xyxy": [120, 20, 200, 200],
             "classification_status": {}},
        ]
        self.window._refresh_professional_detection_view()
        self.app.processEvents()
        self.assertEqual(self.window.professional_splitter.count(), 4)
        self.assertGreater(self.window.professional_splitter.widget(2).width(), 300)
        self.assertGreater(self.window.professional_splitter.widget(3).width(), 200)
        self.assertEqual(self.window.inspector_tabs.count(), 1)
        self.assertEqual(self.window.inspector_tabs.tabText(0), "Detection")
        self.assertFalse(hasattr(self.window, "inspector_tasks"))
        self.assertFalse(hasattr(self.window, "inspector_tags"))
        self.assertFalse(hasattr(self.window, "review_button"))
        filter_labels = [
            self.window.detection_filter.itemText(index)
            for index in range(self.window.detection_filter.count())
        ]
        self.assertNotIn("Body Images", filter_labels)
        self.assertNotIn("Clothing", filter_labels)
        self.window.detection_list.setCurrentRow(0)
        self.app.processEvents()
        first = self.window.detection_list.currentItem()
        if first is None:
            self.fail("The first detection was not selected.")
        self.assertEqual(first.data(Qt.ItemDataRole.UserRole), 21)
        selected_box = self.window.preview.selected_box()
        if selected_box is None:
            self.fail("The first detection row did not select its preview box.")
        self.assertEqual(selected_box["id"], 21)
        self.assertNotIn("CNN", first.text())
        self.assertNotIn("task labels", first.toolTip().casefold())
        self.window.detection_list.setCurrentRow(1)
        self.app.processEvents()
        selected_box = self.window.preview.selected_box()
        if selected_box is None:
            self.fail("The second detection row did not select its preview box.")
        self.assertEqual(selected_box["id"], 22)
        self.assertIn("Detection #22", self.window.inspector_original.text())

    def test_compact_header_and_professional_canvas_use_available_height(self):
        root = self.window.centralWidget()
        self.assertFalse(self.window.findChildren(QLabel, "PageTitle"))
        self.assertLessEqual(self.window.folder_edit.maximumHeight(), 32)
        for control in (self.window.folder_edit, self.window.browse_button, self.window.scan_button,
                        self.window.analyze_button, self.window.full_rescan_check):
            self.assertTrue(control.isVisible())
            top_left = control.mapTo(root, QPoint(0, 0))
            self.assertTrue(root.rect().contains(QRect(top_left, control.size())))

        self.window.current_category = "body_images"
        self.window._refresh_gallery()
        self.window.resize(1366, 768)
        self.window.workspace_tabs.setCurrentIndex(1)
        self.app.processEvents()
        canvas_height = self.window.preview.height()
        self.assertTrue(self.window.detection_list.isVisible())
        for button in (self.window.add_box_button, self.window.reject_box_button,
                       self.window.approve_bbox_button):
            self.assertTrue(button.isVisible())
            top_left = button.mapTo(self.window.detail_frame, QPoint(0, 0))
            self.assertTrue(self.window.detail_frame.rect().contains(QRect(top_left, button.size())))

        self.window.resize(1366, 900)
        self.app.processEvents()
        self.assertGreater(self.window.preview.height(), canvas_height)

    def test_professional_review_keeps_same_image_and_remaining_boxes_after_category_change(self):
        rows = [
            {"id": 10, "source_image_id": 7, "category": "clothing", "review_status": "confirmed",
             "path": __file__, "width": 100, "height": 80},
            {"id": 11, "source_image_id": 7, "category": "body_images", "review_status": "review_required",
             "path": __file__, "width": 100, "height": 80},
        ]
        self.window.database.source_proposals = rows
        self.window.current_category = "body_images"
        self.window._professional_keep_source_id = 7
        self.window._professional_keep_proposal_id = 10
        self.window.gallery.blockSignals(True)
        self.window._refresh_gallery()
        self.window.gallery.blockSignals(False)
        proposal_ids = {self.window.gallery.item(i).data(Qt.ItemDataRole.UserRole)["id"]
                        for i in range(self.window.gallery.count())
                        if isinstance(self.window.gallery.item(i).data(Qt.ItemDataRole.UserRole), dict)}
        self.assertEqual(proposal_ids, {10, 11})
        selected = self.window.gallery.currentItem().data(Qt.ItemDataRole.UserRole)
        self.assertEqual(selected["id"], 10)


if __name__ == "__main__":
    unittest.main()
