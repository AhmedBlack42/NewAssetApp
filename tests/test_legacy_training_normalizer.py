import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts import normalize_legacy_training_source as normalizer
from TrainingDatasetStudio.studio.canonical_sources import CanonicalSourceService
from TrainingDatasetStudio.studio.config import StudioConfig
from TrainingDatasetStudio.studio.importer import BundleImportError
from TrainingDatasetStudio.studio.store import StudioStore


class LegacyTrainingNormalizerTests(unittest.TestCase):
    def test_outdoor_and_swim_keep_human_selected_v1_options(self):
        approved = {
            "location_park": 27,
            "location_beach": 28,
            "fullbody_swimsuit": 17,
            "fullbody_bikini": 18,
        }
        outdoor = normalizer._yolo_target("location_outdoor", 8, approved)
        swim = normalizer._yolo_target("fullbody_swim", 24, approved)

        self.assertEqual(outdoor["mapping_type"], "human_required")
        self.assertIsNone(outdoor["target_class_id"])
        self.assertEqual(outdoor["target_options"], [
            {"id": 27, "name": "location_park"},
            {"id": 28, "name": "location_beach"},
        ])
        self.assertEqual(swim["mapping_type"], "human_required")
        self.assertIsNone(swim["target_class_id"])
        self.assertEqual(swim["target_options"], [
            {"id": 17, "name": "fullbody_swimsuit"},
            {"id": 18, "name": "fullbody_bikini"},
        ])

    def test_topless_and_bottomless_remain_distinct_states(self):
        approved = {"fullbody_bare": 21}
        topless = normalizer._yolo_target("fullbody_topless", 29, approved)
        bottomless = normalizer._yolo_target("fullbody_bottomless", 30, approved)

        self.assertEqual(topless["target_options"], [{"id": 21, "name": "fullbody_bare"}])
        self.assertEqual(bottomless["target_options"], [{"id": 21, "name": "fullbody_bare"}])
        self.assertEqual(topless["fullbody_state"], "topless")
        self.assertEqual(bottomless["fullbody_state"], "bottomless")

    def test_explicit_none_is_not_missing(self):
        missing = normalizer._body_images_target_state(None)
        explicit_none = normalizer._body_images_target_state(
            {"target": False, "evaluated": True})
        positive = normalizer._body_images_target_state(
            {"target": True, "evaluated": True})
        pending = normalizer._body_images_target_state(
            {"target": None, "evaluated": False})

        self.assertEqual(missing["state"], "missing")
        self.assertEqual(explicit_none["state"], "explicit_none")
        self.assertTrue(explicit_none["evaluated"])
        self.assertEqual(positive["state"], "positive")
        self.assertEqual(pending["state"], "pending")

    def test_unresolved_legacy_classes_are_not_assigned_v1_ids(self):
        for source_class in ("action_event", "location_bed"):
            mapping = normalizer._yolo_target(source_class, 99, {"location_park": 27})
            self.assertEqual(mapping["mapping_type"], "unresolved")
            self.assertIsNone(mapping["target_class_id"])

    def test_superseding_preserves_old_version_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "v1-old"
            old.mkdir()
            payload = old / "records.jsonl"
            payload.write_text('{"sample_id":"old"}\n', encoding="utf-8")
            manifest = {
                "content_fingerprint": "old-fingerprint",
                "files": {"records.jsonl": {"sha256": "unchanged"}},
            }
            (old / "dataset_manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8")
            new = root / "v1-new"
            new.mkdir()
            (new / "dataset_manifest.json").write_text(
                json.dumps({"content_fingerprint": "new-fingerprint"}),
                encoding="utf-8")

            normalizer._mark_superseded_versions(
                root, "v1-new", "new-fingerprint")

            updated = json.loads((old / "dataset_manifest.json").read_text(
                encoding="utf-8"))
            self.assertEqual(updated["status"], "superseded")
            self.assertEqual(updated["superseded_by"], "v1-new")
            self.assertEqual(payload.read_text(encoding="utf-8"), '{"sample_id":"old"}\n')

    def test_dataset_version_changes_when_non_record_inventory_changes(self):
        source = {"snapshot": "fixture"}
        records = [{"sample_id": "sample"}]
        target = {"registry": "fixture"}
        first = normalizer._dataset_version(
            "fixture", source, records, target,
            {"unknown_source_group_count": 1})
        corrected = normalizer._dataset_version(
            "fixture", source, records, target,
            {"unknown_source_group_count": 2})

        self.assertNotEqual(first, corrected)

    def test_canonical_write_is_idempotent_and_hash_verification_detects_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            groups = {"schema_version": 1, "verified_groups": [],
                      "unknown_sample_count": 0, "unknown_sample_ids": []}
            first = normalizer._write_dataset(
                root, "fixture_dataset", "cnn_head", {}, {}, {}, [], {},
                groups, {}, {"training_blockers": []})
            duplicate = normalizer._write_dataset(
                root, "fixture_dataset", "cnn_head", {}, {}, {}, [], {},
                groups, {}, {"training_blockers": []})
            self.assertEqual(first["version"], duplicate["version"])
            self.assertTrue(duplicate["duplicate"])
            normalizer.verify_canonical_dataset(Path(first["path"]))

            payload = Path(first["path"]) / "validation_summary.json"
            payload.write_text('{"tampered":true}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "payload hash mismatch"):
                normalizer.verify_canonical_dataset(Path(first["path"]))

    def test_studio_scan_and_import_exclude_superseded_versions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = normalizer._write_dataset(
                root, "fixture_dataset", "cnn_head", {}, {}, {}, [], {},
                {"schema_version": 1, "verified_groups": [],
                 "unknown_sample_count": 0, "unknown_sample_ids": []},
                {}, {"training_blockers": []},
            )
            service = CanonicalSourceService(None, None)
            self.assertEqual(len(service.scan(root)), 1)

            manifest_path = Path(result["path"]) / "dataset_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["status"] = "superseded"
            manifest["superseded_by"] = "v1-replacement"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            self.assertEqual(service.scan(root), [])
            with self.assertRaisesRegex(BundleImportError, "Superseded"):
                service.import_dataset(result["path"])

    def test_studio_import_uses_disposable_store_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = StudioConfig.for_acceptance(root / "studio")
            store = StudioStore(config.database_path)
            store.initialize()
            default_source = config.training_source_dir
            result = normalizer._write_dataset(
                default_source, "fixture_dataset", "cnn_head", {}, {}, {}, [], {},
                {"schema_version": 1, "verified_groups": [],
                 "unknown_sample_count": 0, "unknown_sample_ids": []},
                {}, {"training_blockers": []},
            )
            service = CanonicalSourceService(config, store)

            discovered = service.scan()
            self.assertEqual(len(discovered), 1)
            imported = service.import_dataset(discovered[0]["path"])
            self.assertFalse(imported["duplicate"])
            duplicate = service.import_dataset(discovered[0]["path"])
            self.assertTrue(duplicate["duplicate"])
            self.assertEqual(
                Path(imported["studio_path"]).resolve(),
                (config.storage_dir / "canonical_datasets" / "cnn_head" /
                 "fixture_dataset" / result["version"]).resolve(),
            )

            external_root = root / "external"
            external_copy = external_root / "fixture_dataset" / result["version"]
            external_copy.parent.mkdir(parents=True)
            shutil.copytree(result["path"], external_copy)
            self.assertEqual(len(service.scan(external_root)), 1)
            external_duplicate = service.import_dataset(external_copy)
            self.assertTrue(external_duplicate["duplicate"])
            with store.connect() as db:
                self.assertEqual(db.execute(
                    "SELECT COUNT(*) FROM canonical_dataset_imports"
                ).fetchone()[0], 1)
            self.assertTrue(config.database_path.is_relative_to(config.root))


if __name__ == "__main__":
    unittest.main()
