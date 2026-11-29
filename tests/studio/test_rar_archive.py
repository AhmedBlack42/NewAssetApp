from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from TrainingDatasetStudio.studio.archive import (
    COLAB_RAR_MIN_BYTES,
    RAR_SIGNATURES,
    _archive_size_meets_minimum,
    create_colab_rar,
)


class RarArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="studio_rar_archive_")
        self.root = Path(self.temp.name)
        self.package = self.root / "staged_package"
        self.package.mkdir()
        payload = b"reviewed package fixture"
        (self.package / "dataset.bin").write_bytes(payload)
        hash_files = {
            "dataset.bin": {"sha256": hashlib.sha256(payload).hexdigest(),
                            "bytes": len(payload)},
        }
        (self.package / "hash_manifest.json").write_text(json.dumps({
            "schema_version": 1, "files": hash_files,
        }), encoding="utf-8")
        (self.package / "package_manifest.json").write_text(json.dumps({
            "schema_version": 1,
            "package_type": "test_fixture",
            "files": {
                **hash_files,
                "hash_manifest.json": {
                    "sha256": self._sha256(self.package / "hash_manifest.json"),
                    "bytes": (self.package / "hash_manifest.json").stat().st_size,
                },
            },
        }), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _sha256(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _fake_rar_writer(self, *, signature: bytes = RAR_SIGNATURES[0],
                         corrupt_extracted_file: bool = False):
        def run(command, **_kwargs):
            operation = command[1]
            if operation == "a":
                Path(command[5]).write_bytes(signature)
                return subprocess.CompletedProcess(command, 0, "archive created")
            if operation == "t":
                return subprocess.CompletedProcess(command, 0, "integrity passed")
            if operation == "x":
                destination = Path(command[-1].rstrip("\\/"))
                shutil.copytree(self.package, destination, dirs_exist_ok=True)
                if corrupt_extracted_file:
                    (destination / "dataset.bin").write_bytes(b"changed")
                return subprocess.CompletedProcess(command, 0, "contents extracted")
            raise AssertionError(f"Unexpected RAR writer operation: {operation}")
        return run

    def test_exact_decimal_threshold_boundary(self):
        self.assertEqual(COLAB_RAR_MIN_BYTES, 500_000_000)
        self.assertFalse(_archive_size_meets_minimum(499_999_999))
        self.assertTrue(_archive_size_meets_minimum(500_000_000))

    def test_at_threshold_archive_requires_signature_integrity_and_matching_hashes(self):
        archive = self.root / "staged_package.rar"
        with patch("TrainingDatasetStudio.studio.archive.COLAB_RAR_MIN_BYTES", len(RAR_SIGNATURES[0])), \
                patch("TrainingDatasetStudio.studio.archive.find_rar_writer",
                      return_value="existing-rar-writer.exe"), \
                patch("TrainingDatasetStudio.studio.archive.subprocess.run",
                      side_effect=self._fake_rar_writer()):
            result = create_colab_rar(self.package, archive)

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["archive_size"], len(RAR_SIGNATURES[0]))
        self.assertEqual(result["archive_format"], "RAR")
        self.assertEqual(result["integrity_test"], "passed")
        self.assertEqual(result["contents_test"], "passed")
        self.assertTrue(result["manifest_and_hashes_verified"])

    def test_below_threshold_archive_is_blocked(self):
        archive = self.root / "staged_package.rar"
        with patch("TrainingDatasetStudio.studio.archive.COLAB_RAR_MIN_BYTES",
                   len(RAR_SIGNATURES[0]) + 1), \
                patch("TrainingDatasetStudio.studio.archive.find_rar_writer",
                      return_value="existing-rar-writer.exe"), \
                patch("TrainingDatasetStudio.studio.archive.subprocess.run",
                      side_effect=self._fake_rar_writer()):
            result = create_colab_rar(self.package, archive)

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["archive_size"], len(RAR_SIGNATURES[0]))
        self.assertEqual(result["remaining_bytes"], 1)

    def test_invalid_rar_signature_never_becomes_ready(self):
        archive = self.root / "staged_package.rar"
        with patch("TrainingDatasetStudio.studio.archive.COLAB_RAR_MIN_BYTES",
                   len(RAR_SIGNATURES[0])), \
                patch("TrainingDatasetStudio.studio.archive.find_rar_writer",
                      return_value="existing-rar-writer.exe"), \
                patch("TrainingDatasetStudio.studio.archive.subprocess.run",
                      side_effect=self._fake_rar_writer(signature=b"not-rar")):
            result = create_colab_rar(self.package, archive)

        self.assertEqual(result["status"], "failed")
        self.assertIn("RAR4 or RAR5 signature", result["reason"])

    def test_extracted_hash_mismatch_never_becomes_ready(self):
        archive = self.root / "staged_package.rar"
        with patch("TrainingDatasetStudio.studio.archive.COLAB_RAR_MIN_BYTES",
                   len(RAR_SIGNATURES[0])), \
                patch("TrainingDatasetStudio.studio.archive.find_rar_writer",
                      return_value="existing-rar-writer.exe"), \
                patch("TrainingDatasetStudio.studio.archive.subprocess.run",
                      side_effect=self._fake_rar_writer(corrupt_extracted_file=True)):
            result = create_colab_rar(self.package, archive)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["integrity_test"], "passed")
        self.assertEqual(result["contents_test"], "failed")

    def test_staged_folder_without_writer_is_blocked_not_archive_ready(self):
        with patch("TrainingDatasetStudio.studio.archive.find_rar_writer", return_value=None):
            result = create_colab_rar(self.package, self.root / "staged_package.rar")

        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["rar_available"])
        self.assertIn("No legitimate RAR writer", result["reason"])


if __name__ == "__main__":
    unittest.main()
