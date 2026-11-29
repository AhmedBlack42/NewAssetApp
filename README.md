# NewAssetApp

NewAssetApp is a Windows desktop application for scanning image folders,
reviewing AI detections and bounding boxes, preparing human-confirmed crops,
and exporting user-facing assets or training-data bundles.

It consists of two related but independent applications:

- **NewAssetApp** processes source media and owns Normal Processing,
  Professional Review, the NewAssetApp SQLite database, and local exports.
- **TrainingDatasetStudio** independently imports training bundles, manages
  datasets and model-specific readiness, prepares packages, authorizes training,
  and records training runs.

Legacy Girl Packer is a read-only historical reference. It is not part of the
active application architecture and must not be modified.

## Main capabilities

- Recursive source-image scanning and content-hash indexing.
- YOLO detection and bounded human review of bounding boxes and classes.
- Normal Processing for main categories, crops, tags, confirmation, and exports.
- Professional Review for YOLO detections and bounding-box correction only.
- Independent task-review handoff for CNN model targets.
- Immutable Studio training-bundle export.
- Independent TrainingDatasetStudio import, dataset lifecycle, and package workflows.

## Architecture

NewAssetApp uses a PySide6 desktop UI, SQLite migrations, a scanner/analysis
worker pipeline, and optional local ML checkpoints. Production media and data
remain on the local machine.

TrainingDatasetStudio has its own entry point, virtual environment, SQLite
database, storage directories, contracts, registries, and output tree. It does
not modify NewAssetApp's production database or source media; NewAssetApp bundles
are imported as immutable Studio inputs.

See [architecture](docs/ARCHITECTURE.md) for boundaries and storage details.

## Supported environment

- Windows.
- Python 3.11 x64 is the repository's declared application environment.
- PySide6 desktop UI.
- The dependency versions are declared in `requirements.txt`.
- Local model checkpoints are required for the corresponding analysis features.

The repository has not been validated against an alternate Python version.

## Installation

From the repository root in PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The repository's CPU PyTorch pins are already included in `requirements.txt`.
Do not install or update dependencies for documentation-only changes.

## Launch NewAssetApp

```powershell
.\run_app.ps1
```

or:

```bat
run_app.bat
```

The application entry point is `main.py`. The launcher uses the repository
`.venv` and verifies the dedicated interpreter.

## Launch TrainingDatasetStudio

```powershell
cd .\TrainingDatasetStudio
.\run_app.ps1
```

or:

```bat
TrainingDatasetStudio\run_app.bat
```

Studio has an independent `.venv` under `TrainingDatasetStudio/.venv`.

## Model and checkpoint setup

Use `model_setup.py` only for explicit, locally controlled model setup. Verify
available commands before downloading or copying assets:

```powershell
python model_setup.py --help
python model_setup.py verify
```

Model weights, user media, exports, databases, and Studio packages are local
runtime artifacts. They must not be assumed to be redistributable.

## Testing

Most tests use unittest. A focused smoke or GUI acceptance command should be
run only in a disposable environment:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_gui_acceptance_runner -v
.\.venv\Scripts\python.exe scripts\gui_acceptance\run_gui_acceptance.py --suite smoke --app both
```

The GUI runner uses `QWidget.grab()` and synthetic/offscreen Qt captures. It
is not a live headed-Windows desktop acceptance test.

Do not run migrations or tests against production databases or user media.
Do not train models or run destructive tests without explicit authorization.

## Data, storage, and backups

NewAssetApp stores runtime data under `data/`, `logs/`, `output/`, and
`training_source/` by default. TrainingDatasetStudio uses
`TrainingDatasetStudio/data/`, `storage/`, `outputs/`, and `logs/`.

Back up media and databases deliberately. Never commit runtime databases,
private source collections, generated crops, exports, or model weights unless
the owner has reviewed a separate legal and storage decision.

## Current limitations

- Production dataset readiness is not comprehensively certified.
- Lifecycle checks have used disposable fixtures and do not prove a production
  dataset is ready.
- No real model training was completed as part of the latest lifecycle verification.
- Folder export remains folder-only until a genuine RAR is created and validated;
  the installed writer alone does not make a staged folder RAR-ready.
- The latest legitimate package was approximately 919 KB, below the 500,000,000-byte
  (500 MB decimal) minimum for a real, validated RAR archive. No padding or duplicate
  data is used to meet that requirement.
- Real headed-desktop GUI acceptance is incomplete.
- Existing offscreen screenshots are not evidence of live desktop usability.
- Shared-training resume is not implemented.
- Studio activation does not replace or modify production application assets.

See [CURRENT_PROJECT_STATUS.md](reports/CURRENT_PROJECT_STATUS.md) and
[TRAINING_DATA_LIFECYCLE_CONTINUATION.md](reports/TRAINING_DATA_LIFECYCLE_CONTINUATION.md)
for the evidence behind the current status.

## Documentation

- [NewAssetApp responsibilities](app/README.md)
- [TrainingDatasetStudio](TrainingDatasetStudio/README.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Development](docs/DEVELOPMENT.md)
- [Data and storage](docs/DATA_AND_STORAGE.md)
- [Model and dataset workflow](docs/MODEL_AND_DATASET_WORKFLOW.md)
- [Security](SECURITY.md)
- [Contributing](CONTRIBUTING.md)

## Development status

This is a stabilizing local desktop project with substantial implementation,
focused disposable-fixture tests, and partial GUI verification. It is not
presented as a certified production or public model-training platform.

## Security and privacy

Source images and training data may contain sensitive or personal content.
Databases contain paths and derived metadata. Model checkpoints may be
proprietary. Do not publish runtime files, logs, screenshots, or private
datasets accidentally. Report vulnerabilities according to [SECURITY.md](SECURITY.md).
