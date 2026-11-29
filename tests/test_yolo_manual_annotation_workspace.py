import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from scripts import prepare_yolo_manual_annotation as prep


def _image(path: Path, color: tuple[int, int, int] = (20, 40, 60)) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (20, 20), color).save(path)
    return prep.sha256_file(path)


def _workspace(tmp_path: Path, source: Path | None = None) -> tuple[Path, dict]:
    source = source or tmp_path / "source" / "images" / "sample.jpg"
    digest = _image(source)
    workspace = tmp_path / "workspace"
    image_path = workspace / "images" / f"{digest[:16]}.jpg"
    image_path.parent.mkdir(parents=True)
    shutil.copy2(source, image_path)
    (workspace / "labels").mkdir()
    metadata = workspace / "metadata"
    metadata.mkdir()

    registry = prep.load_registry()
    (metadata / "registry_snapshot.json").write_text(json.dumps(registry), encoding="utf-8")
    (metadata / "classes.txt").write_text(
        "\n".join(prep.ordered_classes(registry)) + "\n", encoding="utf-8")
    entry = {
        "image_id": f"sha256-{digest}",
        "original_source_path": str(source.resolve()),
        "source_sha256": digest,
        "workspace_image_path": str(image_path.resolve()),
        "workspace_image_relative_path": image_path.relative_to(workspace).as_posix(),
        "width": 20,
        "height": 20,
        "source_group": None,
        "verified_source_group": False,
    }
    manifest = {
        "registry_id": registry["registry_id"],
        "images": [entry],
        "source_inventory": {},
    }
    (metadata / "source_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    status_entry = {
        "image_id": entry["image_id"],
        "workspace_image_relative_path": entry["workspace_image_relative_path"],
        "annotation_status": "pending",
        "review_status": "pending",
        "reviewer": None,
        "reviewed_at": None,
        "last_review_timestamp": None,
        "label_relative_path": None,
        "annotation_sha256": None,
        "reviewed_annotation_sha256": None,
        "explicit_empty_review": False,
        "revision_history": [],
    }
    (metadata / "annotation_status.json").write_text(
        json.dumps({"schema_version": 1, "images": [status_entry]}), encoding="utf-8")
    return workspace, entry


def _status(workspace: Path) -> dict:
    return json.loads((workspace / "metadata" / "annotation_status.json").read_text())


class ManualAnnotationWorkspaceTests(unittest.TestCase):
    def temporary_directory(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        return Path(context.name)

    def test_force_refresh_refuses_annotation_work_without_changing_workspace(self):
        tmp_path = self.temporary_directory()
        workspace, entry = _workspace(tmp_path)
        label = workspace / "labels" / (Path(entry["workspace_image_relative_path"]).stem + ".txt")
        label.write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        prep.set_review_status(workspace, entry["image_id"], "annotated", "reviewer")
        before = {path.relative_to(workspace): prep.sha256_file(path)
                  for path in workspace.rglob("*") if path.is_file()}

        with mock.patch.object(prep, "WORKSPACE", workspace):
            with self.assertRaisesRegex(FileExistsError, "Forced refresh refused"):
                prep.prepare(force=True)

        after = {path.relative_to(workspace): prep.sha256_file(path)
                 for path in workspace.rglob("*") if path.is_file()}
        self.assertEqual(after, before)

    def test_sync_preserves_review_and_user_files_and_records_source_revision(self):
        tmp_path = self.temporary_directory()
        source_root = tmp_path / "source"
        source = source_root / "images" / "sample.jpg"
        _image(source)
        workspace, entry = _workspace(tmp_path, source)
        label = workspace / "labels" / (Path(entry["workspace_image_relative_path"]).stem + ".txt")
        label.write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        prep.set_review_status(workspace, entry["image_id"], "reviewed", "reviewer")
        custom_file = workspace / "annotation-notes.txt"
        custom_file.write_text("keep this", encoding="utf-8")
        existing_report = workspace / "metadata" / "sync_report.json"
        existing_report.write_text("user-owned report", encoding="utf-8")
        old_image = Path(entry["workspace_image_path"])
        old_image_hash = prep.sha256_file(old_image)
        old_label_hash = prep.sha256_file(label)
        self.assertEqual(entry["image_id"], f"sha256-{old_image_hash}")
        self.assertEqual(entry["source_sha256"], old_image_hash)

        _image(source, (90, 80, 70))
        _image(source_root / "images" / "new.jpg", (70, 80, 90))
        with mock.patch.object(prep, "SOURCE_ROOT", source_root):
            report = prep.synchronize_workspace(workspace)

        status = _status(workspace)
        reviewed = next(item for item in status["images"] if item["image_id"] == entry["image_id"])
        self.assertEqual(reviewed["annotation_status"], "reviewed")
        self.assertEqual(reviewed["reviewed_annotation_sha256"], old_label_hash)
        self.assertEqual(prep.sha256_file(label), old_label_hash)
        self.assertEqual(custom_file.read_text(encoding="utf-8"), "keep this")
        self.assertEqual(existing_report.read_text(encoding="utf-8"), "user-owned report")
        self.assertNotEqual(Path(report["report_path"]), existing_report)
        self.assertEqual(prep.sha256_file(old_image), old_image_hash)
        self.assertEqual(len(report["changed_source_revisions"]), 1)
        self.assertEqual(report["source_images_added"], 2)
        manifest = json.loads((workspace / "metadata" / "source_manifest.json").read_text())
        original_entry = next(
            item for item in manifest["images"] if item["image_id"] == entry["image_id"])
        self.assertEqual(original_entry["source_sha256"], old_image_hash)
        revisions = [item for item in manifest["images"] if item.get("source_revision_of")]
        self.assertEqual(len(revisions), 1)
        self.assertEqual(revisions[0]["source_revision_of"], entry["image_id"])
        new_status = next(
            item for item in status["images"] if item["image_id"] == revisions[0]["image_id"])
        self.assertEqual(new_status["annotation_status"], "pending")

    def test_sync_reports_disappeared_source_without_deleting_workspace_copy(self):
        tmp_path = self.temporary_directory()
        source_root = tmp_path / "source"
        source = source_root / "images" / "sample.jpg"
        _image(source)
        workspace, entry = _workspace(tmp_path, source)
        retained = Path(entry["workspace_image_path"])
        retained_hash = prep.sha256_file(retained)
        source.unlink()

        with mock.patch.object(prep, "SOURCE_ROOT", source_root):
            report = prep.synchronize_workspace(workspace)

        self.assertEqual(
            report["source_images_missing_from_current_collection"][0]["image_id"],
            entry["image_id"])
        self.assertTrue(retained.is_file())
        self.assertEqual(prep.sha256_file(retained), retained_hash)

    def test_reviewed_label_change_is_marked_stale_and_audited(self):
        tmp_path = self.temporary_directory()
        workspace, entry = _workspace(tmp_path)
        label = workspace / "labels" / (Path(entry["workspace_image_relative_path"]).stem + ".txt")
        label.write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        prep.set_review_status(workspace, entry["image_id"], "reviewed", "reviewer")
        label.write_text("1 0.5 0.5 0.2 0.2\n", encoding="utf-8")

        report = prep.validate(workspace)

        current = _status(workspace)["images"][0]
        self.assertEqual(current["annotation_status"], "needs_correction")
        self.assertEqual(current["review_status"], "stale")
        self.assertTrue(any(
            item.get("event") == "review_invalidated_by_label_change"
            for item in current["revision_history"]))
        self.assertFalse(report["colab_ready"])
        self.assertTrue((workspace / "metadata" / "annotation_review_audit.jsonl").is_file())

    def test_reviewed_empty_requires_explicit_confirmation(self):
        tmp_path = self.temporary_directory()
        workspace, entry = _workspace(tmp_path)
        label = workspace / "labels" / (Path(entry["workspace_image_relative_path"]).stem + ".txt")
        label.write_text("", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "--confirm-empty"):
            prep.set_review_status(workspace, entry["image_id"], "reviewed_empty", "reviewer")
        event = prep.set_review_status(
            workspace, entry["image_id"], "reviewed_empty", "reviewer", confirm_empty=True)
        self.assertTrue(event["explicit_empty_review"])
        self.assertEqual(
            _status(workspace)["images"][0]["reviewed_annotation_sha256"],
            prep.sha256_file(label))
        report = prep.validate(workspace)
        self.assertEqual(report["reviewed_empty_images"], 1)
        self.assertFalse(report["colab_ready"])

    def test_existing_annotation_cannot_be_reset_to_pending(self):
        tmp_path = self.temporary_directory()
        workspace, entry = _workspace(tmp_path)
        label = workspace / "labels" / (Path(entry["workspace_image_relative_path"]).stem + ".txt")
        label.write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        prep.set_review_status(workspace, entry["image_id"], "reviewed", "reviewer")
        label.unlink()
        before = _status(workspace)

        with self.assertRaisesRegex(ValueError, "cannot be reset to pending"):
            prep.set_review_status(workspace, entry["image_id"], "pending", "reviewer")

        self.assertEqual(_status(workspace), before)

    def test_review_status_cli_records_annotation_by_stable_image_id(self):
        tmp_path = self.temporary_directory()
        workspace, entry = _workspace(tmp_path)
        label = workspace / "labels" / (Path(entry["workspace_image_relative_path"]).stem + ".txt")
        label.write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable, str(Path(prep.__file__)), "review-status",
                "--workspace", str(workspace), "--image-id", entry["image_id"],
                "--status", "annotated", "--reviewer", "cli-reviewer",
            ],
            check=True, capture_output=True, text=True,
        )

        self.assertIn('"new_state": "annotated"', result.stdout)
        status = _status(workspace)["images"][0]
        self.assertEqual(status["annotation_status"], "annotated")
        self.assertEqual(status["reviewer"], "cli-reviewer")
        self.assertTrue(status["last_review_timestamp"])

    def test_historical_inventory_reconciles_global_stems_and_reports_exceptions(self):
        tmp_path = self.temporary_directory()
        root = tmp_path / "historical"
        for relative in (
            "images/train/a.jpg", "images/train/b.jpg", "images/train/c.jpg",
            "labels/val/a.txt", "labels/train/b.txt", "labels/train/orphan.txt",
        ):
            path = root / relative
            if path.suffix == ".jpg":
                _image(path)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
        (root / "labels" / "val" / "a.txt").write_text("bad row\n", encoding="utf-8")
        (root / "labels" / "train" / "b.txt").write_text("", encoding="utf-8")
        (root / "labels" / "train" / "orphan.txt").write_text("0 0.5 0.5 0.2 0.2\n")

        result = prep.audit_historical_inventory(root)

        self.assertEqual(result["image_file_count"], 3)
        self.assertEqual(result["annotation_label_file_count"], 3)
        self.assertEqual(result["matching_image_label_pairs"], 2)
        self.assertEqual(result["images_without_labels"], 1)
        self.assertEqual(result["labels_without_images"], 1)
        self.assertEqual(result["empty_label_files"], 1)
        self.assertEqual(result["nonempty_label_files"], 1)
        self.assertEqual(result["files_with_invalid_line_structure"], 1)
        self.assertEqual(result["pair_split_directory_mismatch_count"], 1)
        self.assertTrue(result["arithmetic"]["image_reconciliation_matches"])
        self.assertTrue(result["arithmetic"]["label_reconciliation_matches"])

    def test_explicit_photoshoot_memberships_are_required_for_verified_groups(self):
        tmp_path = self.temporary_directory()
        workspace, entry_a = _workspace(tmp_path)
        source_b = tmp_path / "source" / "images" / "other.jpg"
        digest_b = _image(source_b, (120, 110, 100))
        manifest_path = workspace / "metadata" / "source_manifest.json"
        manifest = json.loads(manifest_path.read_text())
        image_b = workspace / "images" / f"{digest_b[:16]}.jpg"
        shutil.copy2(source_b, image_b)
        entry_b = {
            **entry_a,
            "image_id": f"sha256-{digest_b}",
            "original_source_path": str(source_b.resolve()),
            "source_sha256": digest_b,
            "workspace_image_path": str(image_b.resolve()),
            "workspace_image_relative_path": image_b.relative_to(workspace).as_posix(),
        }
        manifest["images"].append(entry_b)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        database = tmp_path / "newasset.sqlite3"
        connection = sqlite3.connect(database)
        connection.executescript("""
            CREATE TABLE source_images(id INTEGER PRIMARY KEY, content_sha256 TEXT);
            CREATE TABLE asset_proposals(id INTEGER PRIMARY KEY, source_image_id INTEGER);
            CREATE TABLE photoshoot_groups(id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE photoshoot_memberships(group_id INTEGER, proposal_id INTEGER);
            INSERT INTO photoshoot_groups VALUES (1, 'explicit group');
        """)
        for index, digest in enumerate((entry_a["source_sha256"], digest_b), 1):
            connection.execute("INSERT INTO source_images VALUES (?, ?)", (index, digest))
            connection.execute("INSERT INTO asset_proposals VALUES (?, ?)", (index, index))
            connection.execute("INSERT INTO photoshoot_memberships VALUES (1, ?)", (index,))
        connection.commit()
        connection.close()

        result = prep.source_group_evidence(
            workspace, bundle_root=tmp_path / "no-bundles",
            studio_db=tmp_path / "no-studio.sqlite3", newasset_db=database)

        self.assertEqual(result["verified_source_group_count"], 1)
        self.assertEqual(result["verified_source_groups"][0]["image_count"], 2)
        self.assertEqual(result["unresolved_images"], 0)
        self.assertEqual(result["readiness"], "blocked")
        self.assertFalse(result["minimum_achievable_from_verified_evidence"])


if __name__ == "__main__":
    unittest.main()
