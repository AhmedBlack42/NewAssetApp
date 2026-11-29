from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.config import AppConfig
from TrainingDatasetStudio.studio.config import StudioConfig


class DatabasePathIsolationTests(unittest.TestCase):
    def test_newassetapp_default_database_is_in_owner_data_directory(self):
        config = AppConfig()
        self.assertEqual(
            config.database_path.resolve(),
            (Path(config.data_dir).resolve() / "newassetapp.sqlite3"),
        )
        diagnostics = config.startup_diagnostics()
        self.assertEqual(diagnostics["application"], "NewAssetApp")
        self.assertIn("NewAssetApp", diagnostics["python_executable"])

    def test_newassetapp_acceptance_database_override_stays_within_acceptance_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = AppConfig(database_path_override=root / "data" / "other.sqlite3",
                               data_dir_override=root / "data")
            config.validate_owned_paths()
            self.assertEqual(
                config.database_path.parent.resolve(),
                (root / "data").resolve(),
            )

    def test_studio_database_is_in_studio_data_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = StudioConfig.for_acceptance(root)
            config.validate_owned_paths()
            self.assertEqual(
                config.database_path.resolve(),
                (root / "data" / "studio.sqlite3").resolve(),
            )


if __name__ == "__main__":
    unittest.main()
