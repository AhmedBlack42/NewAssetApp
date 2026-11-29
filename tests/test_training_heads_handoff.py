from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.core.database import Database
from app.core.output_exporter import build_normal_output_plan, export_normal_output
from app.core.training_source_exporter import export_training_source_bundle
from app.core.yolo_registry import approved_yolo_classes
from normal_crop_test_support import register_successful_normal_export
from TrainingDatasetStudio.studio.config import StudioConfig
from TrainingDatasetStudio.studio.datasets import DatasetService
from TrainingDatasetStudio.studio.importer import BundleImporter
from TrainingDatasetStudio.studio.store import StudioStore


ROOT = Path(__file__).resolve().parents[1]


class TrainingHeadsHandoffTests(unittest.TestCase):
    def test_normal_accessory_example_preserves_tags_and_target_through_studio_import(self):
        with tempfile.TemporaryDirectory(prefix="accessory_studio_handoff_") as temp:
            root = Path(temp)
            source_path = root / "source.png"
            Image.new("RGB", (1600, 900), "teal").save(source_path)
            source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
            database = Database(root / "newasset.sqlite3")
            database.initialize()
            source_id, _ = database.upsert_source_image({
                "path": str(source_path.resolve()), "sha256": source_hash,
                "width": 1600, "height": 900, "file_size": source_path.stat().st_size,
                "modified_ns": source_path.stat().st_mtime_ns,
            })
            class_id = next(
                class_id for class_id, class_name in approved_yolo_classes().items()
                if class_name == "boobs"
            )
            detection = database.record_yolo_detection(
                source_id, model_id="fixture", model_digest="source-model",
                class_id=class_id, class_name="boobs", confidence=.9,
                bbox_xyxy=[100, 150, 1500, 750],
            )
            proposal_id = int(detection["proposal_id"])
            database.ensure_active_detection_crop(int(detection["detection_id"]))
            database.save_normal_crop_choice(
                proposal_id, "body_images", main_tag="boobs",
                subtags=["pasties", "nc"], location="home",
                corruption_cnn_target="conservative",
            )
            database.confirm_normal_crop_human_tags(proposal_id)

            plan = build_normal_output_plan(database, root / "normal-output", [proposal_id])
            exported = export_normal_output(database, plan)
            self.assertEqual((exported["written_count"], exported["failure_count"]), (1, 0),
                             exported["failures"])
            self.assertEqual(exported["training_failure_count"], 0)
            self.assertEqual(len(exported["training_example_ids"]), 2)

            bundle = export_training_source_bundle(database, root / "handoff")
            manifest = json.loads(Path(bundle["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["records"]), 2)
            record = manifest["records"][0]
            structured = record["labels"]["structured"]
            normal_record = next(
                row for row in database.normal_crop_records()
                if int(row["id"]) == proposal_id
            )
            self.assertEqual(record["model"]["id"], "unified_body_images_fullbody_cnn")
            self.assertEqual(record["labels"]["class_label"], "bodypart_acc")
            self.assertEqual(structured["output_group"], "body_images")
            self.assertEqual(set(structured["human_confirmed_labels"]), {"pasties", "nc"})
            self.assertEqual(structured["location"], "home")
            self.assertEqual(structured["human_classification"], {
                "category": "body_images",
                "main_tag": "boobs",
                "subtags": ["pasties", "nc"],
                "location": "home",
                "taxonomy_version": normal_record["normal_taxonomy_version"],
                "human_confirmed": True,
            })
            self.assertNotEqual(
                structured["human_classification"]["taxonomy_version"],
                structured["taxonomy_version"],
            )
            self.assertEqual(structured["body_images_target_mask"], {
                "cum": {"target": None, "evaluated": False},
                "accessory": {"target": True, "evaluated": True},
            })

            config = StudioConfig(root=root / "studio")
            config.ensure_directories()
            shutil.copytree(ROOT / "TrainingDatasetStudio" / "contracts",
                            config.contract_dir, dirs_exist_ok=True)
            store = StudioStore(config.database_path)
            store.initialize()
            imported = BundleImporter(config, store).import_bundle(bundle["directory"])
            self.assertEqual((imported["accepted"], imported["warning"], imported["quarantined"]),
                             (2, 0, 0))
            imported_record = next(
                row for row in store.list_records(task="body_images_classification")
                if row["status"] == "accepted"
            )
            self.assertTrue(imported_record["training_eligible"])
            imported_structured = imported_record["annotation"]["labels"]["structured"]
            self.assertEqual(imported_record["annotation"]["body_images_target_mask"],
                             structured["body_images_target_mask"])
            self.assertEqual(imported_structured["human_confirmed_labels"], ["pasties", "nc"])
            self.assertEqual(imported_structured["location"], "home")
            self.assertEqual(imported_structured["human_classification"],
                             structured["human_classification"])

    def test_all_heads_and_clothing_tasks_export_import_validate_and_package(self):
        with tempfile.TemporaryDirectory(prefix="all_heads_handoff_") as temp:
            root = Path(temp)
            source_path = root / "source.png"
            Image.new("RGB", (900, 900), "teal").save(source_path)
            source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
            database = Database(root / "newasset.sqlite3")
            database.initialize()
            source_id, _ = database.upsert_source_image({
                "path": str(source_path.resolve()), "sha256": source_hash, "width": 900, "height": 900,
                "file_size": source_path.stat().st_size, "modified_ns": source_path.stat().st_mtime_ns,
            })
            source_path_b = root / "source_validation.png"
            Image.new("RGB", (900, 900), "navy").save(source_path_b)
            source_hash_b = hashlib.sha256(source_path_b.read_bytes()).hexdigest()
            source_id_b, _ = database.upsert_source_image({
                "path": str(source_path_b.resolve()), "sha256": source_hash_b,
                "width": 900, "height": 900, "file_size": source_path_b.stat().st_size,
                "modified_ns": source_path_b.stat().st_mtime_ns,
            })

            self._professional_head(database, source_id, 3, "boobs", {
                "category": "body_images", "main_tag": "boobs", "subtags": ["cum"],
                "body_images_cnn_target": "bodypart_cum",
            }, ["body_images"])
            self._professional_head(database, source_id, 20, "fullbody_clothed", {
                "category": "fullbody", "main_tag": "clothed", "state_spec": "clothed",
                "fullbody_output_category": "fullbody", "fullbody_cnn_target": "bra",
            }, ["fullbody"])
            self._professional_head(database, source_id, 2, "portrait_frame", {
                "category": "body_images", "main_tag": "portrait", "arousal_cnn_target": "aroused",
                "corruption_classifier_target": "conservative",
            }, ["portrait", "arousal", "corruption"])
            self._professional_head(database, source_id, 0, "person", {
                "category": "others", "corruption_classifier_target": "slut",
            }, ["corruption"])
            self._professional_head(database, source_id_b, 3, "boobs", {
                "category": "body_images", "main_tag": "boobs", "subtags": ["cum"],
                "body_images_cnn_target": "bodypart_cum",
            }, ["body_images"])
            self._professional_head(database, source_id_b, 20, "fullbody_clothed", {
                "category": "fullbody", "main_tag": "clothed", "state_spec": "clothed",
                "fullbody_output_category": "fullbody", "fullbody_cnn_target": "panty",
            }, ["fullbody"])
            self._professional_head(database, source_id_b, 2, "portrait_frame", {
                "category": "body_images", "main_tag": "portrait", "arousal_cnn_target": "aroused",
                "corruption_classifier_target": "conservative",
            }, ["portrait", "arousal", "corruption"])
            self._professional_head(database, source_id_b, 0, "person", {
                "category": "others", "corruption_classifier_target": "slut",
            }, ["corruption"])

            normal_clothing = database.record_yolo_detection(
                source_id, model_id="fixture", model_digest="source-model", class_id=7,
                class_name="boobs_cover_item", confidence=.9, bbox_xyxy=[250, 150, 650, 550])
            database.save_normal_crop_choice(
                normal_clothing["proposal_id"], "clothing", main_tag="heels",
                clothing_broad_family="footwear", clothing_cover_area="accessory_footwear",
                arousal_cnn_target="aroused", corruption_cnn_target="conservative",
                clothing_broad_cnn_target="footwear", clothing_fine_cnn_target="heels")
            database.ensure_active_detection_crop(int(normal_clothing["detection_id"]))
            database.confirm_normal_crop_human_tags(normal_clothing["proposal_id"])
            register_successful_normal_export(database, normal_clothing["proposal_id"])
            database.confirm_normal_crop_classification(normal_clothing["proposal_id"])

            normal_accessory = database.record_yolo_detection(
                source_id_b, model_id="fixture", model_digest="source-model", class_id=3,
                class_name="boobs", confidence=.9, bbox_xyxy=[100, 325, 800, 575])
            accessory_proposal_id = int(normal_accessory["proposal_id"])
            database.ensure_active_detection_crop(int(normal_accessory["detection_id"]))
            database.save_normal_crop_choice(
                accessory_proposal_id, "body_images", main_tag="boobs",
                subtags=["pasties", "nc"], location="home",
                corruption_cnn_target="conservative")
            database.confirm_normal_crop_human_tags(accessory_proposal_id)
            accessory_plan = build_normal_output_plan(
                database, root / "normal-output", [accessory_proposal_id])
            accessory_export = export_normal_output(database, accessory_plan)
            self.assertEqual((accessory_export["written_count"],
                              accessory_export["failure_count"]), (1, 0),
                             accessory_export["failures"])
            self.assertEqual(accessory_export["training_failure_count"], 0)
            self.assertEqual(len(accessory_export["training_example_ids"]), 2)

            detection = database.record_yolo_detection(
                source_id, model_id="fixture", model_digest="source-model", class_id=1,
                class_name="face", confidence=.9, bbox_xyxy=[250, 150, 650, 550])
            database.save_correction(
                detection["proposal_id"], {
                    "category": "body_images", "main_tag": "face", "validity_state": "valid",
                    "bbox_xyxy": [260, 160, 640, 540], "yolo_annotation_registry_id": "newassetapp_yolo_detector_v1",
                    "yolo_annotation_class_id": 1, "yolo_annotation_class_name": "face",
                }, decision_type="corrected", final_state="confirmed", target_yolo_training_eligible=True)

            bundle = export_training_source_bundle(database, root / "handoff")
            from app.core.training_source_exporter import _canonical_sha256
            import json
            manifest = json.loads(Path(bundle["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], 4)
            self.assertEqual(manifest["bundle_sha256"], _canonical_sha256(
                {key: value for key, value in manifest.items() if key != "bundle_sha256"}))
            self.assertEqual(len(manifest["records"]), 21,
                             [(row["task"], row["labels"]["class_label"],
                               row["labels"]["structured"].get("output_group"))
                              for row in manifest["records"]] +
                             [(row["task_head"], row["class_label"])
                              for row in database.current_training_examples()] +
                             [("excluded", row.get("task"), row.get("reason"), row.get("labels"))
                              for row in manifest["excluded_records"]])
            self.assertEqual(len(manifest["excluded_records"]), 0)
            shared_examples = [row for row in database.current_training_examples()
                               if row.get("task_head") in {"portrait", "arousal", "corruption"}]
            frame_ids = {row["detection_id"] for row in shared_examples
                         if row.get("task_head") == "portrait"}
            same_frame_ids = [detection_id for detection_id in frame_ids
                              if {row["task_head"] for row in shared_examples
                                  if row["detection_id"] == detection_id}
                              >= {"portrait", "arousal", "corruption"}]
            self.assertEqual(len(same_frame_ids), 2)
            for detection_id in same_frame_ids:
                self.assertEqual({row["task_head"] for row in shared_examples
                                  if row["detection_id"] == detection_id},
                                 {"portrait", "arousal", "corruption"})
            for head in ("body_images", "fullbody", "portrait", "arousal", "corruption"):
                record = next(row for row in manifest["records"]
                              if row["labels"]["structured"].get("output_group") == head)
                self.assertTrue(record["review"]["human_confirmed"])
                self.assertTrue(record["review"]["eligible"])
            self.assertEqual(len(next(row for row in manifest["records"]
                                      if row["labels"]["class_label"] == "face")["provenance"]["correction_events"]), 1)

            config = StudioConfig(root=root / "studio")
            config.ensure_directories()
            shutil.copytree(ROOT / "TrainingDatasetStudio" / "contracts", config.contract_dir,
                            dirs_exist_ok=True)
            store = StudioStore(config.database_path)
            store.initialize()
            imported = BundleImporter(config, store).import_bundle(bundle["directory"])
            self.assertEqual((imported["accepted"], imported["warning"], imported["quarantined"]),
                             (21, 0, 0))
            shared_task_names = ("body_images_classification", "fullbody_state_classification",
                                 "portrait_classification", "arousal_classification",
                                 "corruption_classification")
            shared_records = [row for task in shared_task_names for row in store.list_records(task=task)
                              if row["status"] == "accepted"]
            segmented_records = [row for row in shared_records if row["training_bundle_id"] is not None]
            partial_body_images = [row for row in shared_records
                                   if row["task"] == "body_images_classification"]
            self.assertTrue(partial_body_images)
            self.assertEqual(len(partial_body_images), 3)
            self.assertTrue(all(row["training_bundle_id"] is not None for row in partial_body_images))
            self.assertEqual(len(segmented_records), 16)
            self.assertEqual(len({row["training_bundle_id"] for row in segmented_records}), 1)
            shared_bundle = next(row for row in store.list_training_bundles()
                                 if row["task"] == "shared_cnn")
            self.assertEqual(shared_bundle["task"], "shared_cnn")
            self.assertEqual(shared_bundle["record_count"], 16)
            self.assertEqual(shared_bundle["max_bytes"], 5_000_000_000)
            datasets = DatasetService(store, config.output_dir)
            tasks = {
                "yolo_detection": "yolo",
                "body_images_classification": "cnn",
                "fullbody_state_classification": "cnn",
                "portrait_classification": "cnn",
                "arousal_classification": "cnn",
                "corruption_classification": "cnn",
                "broad_clothing_classification": "cnn",
                "detailed_clothing_classification": "cnn",
            }
            shared_versions = {}
            for task, package_type in tasks.items():
                eligible_records = [
                    row for row in store.list_records(task=task)
                    if row["status"] == "accepted"
                    and row["human_confirmed"]
                    and row["training_eligible"]
                ]
                if task == "body_images_classification" and not eligible_records:
                    continue
                record = next(row for row in eligible_records)
                dataset_id = datasets.create_dataset(
                    f"dataset {task}", task, record["registry_id"], record["registry_version"],
                    training_bundle_id=(None if task in {
                        "body_images_classification",
                        "fullbody_state_classification",
                        "portrait_classification",
                        "arousal_classification",
                        "corruption_classification",
                    } else record["training_bundle_id"]),
                    model_id=("unified_body_images_fullbody_cnn" if task in {
                        "body_images_classification",
                        "fullbody_state_classification",
                        "portrait_classification",
                        "arousal_classification",
                        "corruption_classification",
                    } else None))
                records_for_task = [item for item in store.list_records(task=task) if item["status"] == "accepted"]
                split_overrides = ({int(item["id"]): ("train" if item["source_sha256"] == source_hash else "validation")
                                    for item in records_for_task}
                                   if task in {"body_images_classification", "fullbody_state_classification",
                                               "portrait_classification", "arousal_classification",
                                               "corruption_classification"} else None)
                version_id = datasets.create_version(dataset_id, split_overrides=split_overrides)
                datasets.finalize(version_id)
                if split_overrides is not None:
                    shared_versions[{"body_images_classification": "body_images",
                                     "fullbody_state_classification": "fullbody",
                                     "portrait_classification": "portrait",
                                     "arousal_classification": "arousal",
                                     "corruption_classification": "corruption"}[task]] = version_id
                target = config.output_dir / f"package_{task}"
                package = datasets.export_colab(version_id, target)
                self.assertEqual(package["package_type"], package_type)
                self.assertTrue((target / "hash_manifest.json").is_file())
                if task == "yolo_detection":
                    label_files = list((target / "dataset" / "labels").rglob("*.txt"))
                    self.assertEqual(len(label_files), 2)
                    self.assertEqual(sum(len(path.read_text(encoding="utf-8").splitlines())
                                         for path in label_files), 3)
            shared_package_dir = config.output_dir / "shared_cnn_package"
            shared_package = datasets.export_shared_cnn_colab(shared_versions, shared_package_dir)
            self.assertEqual(shared_package["package_type"], "shared_five_head_cnn")
            shared_manifest = json.loads(
                (shared_package_dir / "shared_dataset.json").read_text(encoding="utf-8"))
            accessory_record = next(
                row for row in shared_manifest["records"]
                if row["task_head"] == "body_images" and row["class_label"] == "bodypart_acc"
            )
            self.assertEqual(accessory_record["body_images_target_mask"], {
                "cum": {"target": None, "evaluated": False},
                "accessory": {"target": True, "evaluated": True},
            })
            self.assertEqual(set(accessory_record["human_confirmed_labels"]), {"pasties", "nc"})

    @staticmethod
    def _professional_head(database, source_id, class_id, class_name, fields, heads):
        bbox = [240, 160, 660, 740] if class_name == "person" else [200, 120, 700, 780]
        detection = database.record_yolo_detection(
            source_id, model_id="fixture", model_digest="source-model", class_id=class_id,
            class_name=class_name, confidence=.9, bbox_xyxy=bbox)
        payload = {"validity_state": "valid", "bbox_xyxy": bbox, **fields}
        target_yolo = heads == ["body_images"]
        if target_yolo:
            payload.update({"yolo_annotation_registry_id": "newassetapp_yolo_detector_v1",
                            "yolo_annotation_class_id": class_id,
                            "yolo_annotation_class_name": class_name})
        database.save_correction(detection["proposal_id"], payload,
                                 decision_type="corrected", final_state="confirmed",
                                 shared_cnn_training_tasks=heads,
                                 target_yolo_training_eligible=target_yolo)


if __name__ == "__main__":
    unittest.main()
