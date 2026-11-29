from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from TrainingDatasetStudio.studio.config import StudioConfig
from TrainingDatasetStudio.studio.store import StudioStore
from TrainingDatasetStudio.studio.gui import StudioWindow
from TrainingDatasetStudio.studio.datasets import DatasetService

from ..qt_helpers import process_events
from .studio_smoke import run as studio_smoke


def run(app, fixture, output_root, resolutions, capture: bool = True):
    result = studio_smoke(app, fixture, output_root, resolutions, capture=capture)
    config = StudioConfig(root=fixture.root / "studio")
    config.ensure_directories()
    store = StudioStore(config.database_path)
    store.initialize()
    window = StudioWindow(config, store)
    window.show()
    process_events(app)

    def reject_unexpected_dialog(*args, **kwargs):
        title = str(args[1]) if len(args) > 1 else "unknown title"
        text = str(args[2]) if len(args) > 2 else "unknown message"
        raise AssertionError(f"Unexpected Studio dialog: {title}: {text}")

    bundle_dirs = [path for path in fixture.handoff_dir.iterdir()
                   if path.is_dir() and (path / "manifest.json").is_file()]
    if not bundle_dirs:
        raise AssertionError("Disposable NewAssetApp handoff bundle was not generated.")
    with patch("TrainingDatasetStudio.studio.gui.QMessageBox.critical",
               side_effect=reject_unexpected_dialog), \
            patch("TrainingDatasetStudio.studio.gui.QMessageBox.warning",
                  side_effect=reject_unexpected_dialog), \
            patch("TrainingDatasetStudio.studio.gui.QMessageBox.information",
                  side_effect=reject_unexpected_dialog), \
            patch("TrainingDatasetStudio.studio.gui.QMessageBox.question",
                  side_effect=reject_unexpected_dialog):
        window.studio_navigation.setCurrentRow(7)
        process_events(app)
        window.staging_bundle_path.setText(str(bundle_dirs[0]))
        window.staging_import_button.click()
        process_events(app)
        if not window.staging_status.text().startswith("Import committed."):
            raise AssertionError(
                f"Studio did not report the committed import accurately: {window.staging_status.text()}")
        accepted = [record for record in store.list_records(status="accepted")]
        if not accepted:
            raise AssertionError("Studio import produced no accepted records.")
        training_eligible = [
            row for row in accepted
            if row["human_confirmed"] and row["training_eligible"]
            and row["training_bundle_id"] is not None
        ]
        if not training_eligible:
            raise AssertionError("Imported records include no human-confirmed training-bundle member.")
        selected_record = training_eligible[0]
        window.studio_navigation.setCurrentRow(3)
        process_events(app)
        record_index = next(
            (index for index in range(window.record_list.count())
             if window.record_list.item(index).data(Qt.ItemDataRole.UserRole)
             == selected_record["id"]),
            -1,
        )
        if record_index < 0:
            raise AssertionError("Studio did not show the eligible imported record.")
        window.record_list.setCurrentRow(record_index)
        process_events(app)
        record = window.current_record
        if record is None:
            raise AssertionError("Studio Dataset Records did not select an imported record.")
        window.studio_navigation.setCurrentRow(2)
        process_events(app)
        window.dataset_name.setText("Disposable GUI acceptance dataset")
        window.dataset_task.setCurrentText(record["task"])
        window.dataset_registry.setText(record["registry_id"] or "")
        window.dataset_registry_version.setText(record["registry_version"] or "")
        window.create_dataset_button.click()
        process_events(app)
        if not window.dataset_combo.count():
            raise AssertionError("Studio did not create a disposable dataset.")
        window.create_version_button.click()
        process_events(app)
        version_id = window.version_combo.currentData()
        if version_id is None:
            raise AssertionError("Studio did not create a dataset version.")
        window.finalize_version_button.click()
        process_events(app)
        package_root = fixture.output_dir / "gui_acceptance_colab_package"
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(fixture.output_dir)):
            with patch("TrainingDatasetStudio.studio.gui.QMessageBox.information", return_value=None):
                window.export_colab_button.click()
                process_events(app)
        package_dirs = [
            path for path in fixture.output_dir.iterdir()
            if path.is_dir() and (path / "metadata.json").is_file()
        ]
        if not package_dirs:
            raise AssertionError("Studio package did not produce metadata.json.")
        package_root = package_dirs[-1]
        if not (package_root / "hash_manifest.json").is_file():
            raise AssertionError("Studio package did not produce hash_manifest.json.")
        package_manifest_path = package_root / "package_manifest.json"
        if not package_manifest_path.is_file():
            raise AssertionError("Studio package did not produce package_manifest.json.")
        package_manifest = json.loads(package_manifest_path.read_text(encoding="utf-8"))
        if (package_manifest.get("rar_minimum_bytes") != 500_000_000
                or package_manifest.get("rar_status") != "staged_directory_only"):
            raise AssertionError("Studio package did not preserve the exact staged-folder RAR status.")
    window.close()
    process_events(app)
    result["interactions"] = [{
        "accepted_records": len(accepted),
        "dataset_name": "Disposable GUI acceptance dataset",
        "version_id": int(version_id),
        "package_records": len(store.version_rows(int(version_id))),
        "package_path": str(package_root),
    }]
    result["note"] = "Studio import, record selection, dataset creation, immutable version finalization, and Colab package export were exercised with disposable data."
    return result
