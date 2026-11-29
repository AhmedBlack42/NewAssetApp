# Architecture

## Application boundaries

### NewAssetApp

NewAssetApp owns source-media scanning, local database state, detection/proposal
review, crop/export behavior, and user-facing output.

Primary code areas:

- `main.py`: application entry point.
- `app/gui/`: PySide6 UI.
- `app/core/database.py`: schema and runtime database operations.
- `app/workers/`: scanning, analysis, and export workers.
- `app/core/training_source_exporter.py`: Studio bundle handoff.

### TrainingDatasetStudio

TrainingDatasetStudio owns imported bundle validation, its own SQLite store,
model/task datasets, immutable versions, package generation, training
authorization, run records, and artifact workflows.

Primary code areas:

- `TrainingDatasetStudio/main.py`: Studio entry point.
- `TrainingDatasetStudio/studio/store.py`: Studio persistence.
- `TrainingDatasetStudio/studio/importer.py`: bundle validation/import.
- `TrainingDatasetStudio/studio/datasets.py`: dataset and package lifecycle.
- `TrainingDatasetStudio/studio/training.py`: training authorization and runs.

Studio must not directly modify NewAssetApp production data. The handoff is
through immutable training-source bundles.

## Data flow

1. NewAssetApp scans source media and stores source hashes.
2. Analysis creates detections and proposals.
3. A human review creates effective boxes, targets, eligibility, and exports.
4. NewAssetApp creates a Studio training-source bundle.
5. Studio imports and validates the bundle.
6. Studio builds model/task-specific dataset versions and source-group splits.
7. Studio validates and exports packages.
8. Training requires package, registry, media, readiness, and explicit authorization checks.

## Storage boundaries

NewAssetApp runtime storage:

- `data/`: application databases and runtime data.
- `logs/`: application logs.
- `output/`: user-facing exports.
- `training_source/bundles/`: Studio handoff bundles.

TrainingDatasetStudio runtime storage:

- `data/`: Studio SQLite database.
- `storage/`: imported media and Studio storage.
- `outputs/`: packages and artifacts.
- `logs/`: Studio logs.

## Legacy boundary

Legacy Girl Packer is not imported or modified. It may be retained as historical
reference material only.
