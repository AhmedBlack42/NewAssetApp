# NewAssetApp

NewAssetApp is the source-media processing desktop application in this
repository.

## Responsibilities

- Scan and index image folders.
- Store source, detection, proposal, correction, crop, and export metadata.
- Run local YOLO and optional CNN/model-assisted analysis.
- Perform Normal Processing.
- Provide YOLO/BBox-only Professional Review.
- Export user-facing assets.
- Create immutable training-bundle handoff data for TrainingDatasetStudio.

NewAssetApp does not contain or modify TrainingDatasetStudio's database.

## Workflows

### Normal Processing

Normal Processing supports source navigation, AI proposal review, effective
YOLO class and bounding-box visibility, crop preview and freshness checks,
category/tag choices, independent Body Images controls, and user-facing export.

Training eligibility is human-confirmation state, not the same as successful
asset export.

### Professional Review

Professional Review is strictly YOLO detection and bounding-box review:
detectable class, original/effective box, and human bbox/class confirmation.
It must not present CNN task cards or classification decisions as part of
Professional Review.

### Training-data handoff

**Export Studio source** creates a versioned, immutable bundle in
`training_source/bundles/`. The bundle contains reviewed records and verified
source references, but is not a dataset split or training package.

## Entry points and configuration

- Application entry point: `main.py`.
- Windows launchers: `run_app.bat`, `run_app.ps1`.
- Runtime configuration: `app/config.py` and `config.json`.
- Database and migrations: `app/core/database.py`.
- Main UI: `app/gui/main_window.py`.

Acceptance launch overrides database, data, output, and log paths only for
disposable roots. They must not overlap production storage.

### YOLO checkpoint compatibility and activation

The approved detector taxonomy is
`TrainingDatasetStudio/registries/yolo_detector_v1.json`. Analysis validates
the checkpoint's embedded ID/name mapping and explicit activation metadata
before processing any indexed image. `models/yolo/best.pt` is a historical
32-class checkpoint and must not be remapped or activated for the approved
31-class registry.

Stage a manually trained checkpoint and its authoritative, one-name-per-line
labels file under `models/yolo_candidates/<candidate>/`. The activation script
also verifies the labels embedded in the checkpoint and asks for explicit
confirmation:

```powershell
.\.venv\Scripts\python.exe scripts\activate_yolo_checkpoint.py `
  --checkpoint models\yolo_candidates\<candidate>\best.pt `
  --labels models\yolo_candidates\<candidate>\classes.txt `
  --provenance "Describe the verified Colab training run"
```

Activation writes `data/models/active_yolo.json`; analysis remains blocked if
the checkpoint hash, provenance, activation record, or exact class mapping no
longer matches. The configuration's optional `yolo_checkpoint` path must refer
to the explicitly activated checkpoint when set.

## Dependencies

Python dependencies are consolidated in `requirements.txt`. The repository
expects Python 3.11 x64 for the documented environment.

## Supported exports

- User-facing processed assets and crop exports.
- YOLO/Studio immutable source bundles.
- Existing package/export code may generate other dataset formats, but these
  formats must not be described as model-training completion.

## Testing

Focused GUI and source-side tests are under `tests/`. The GUI acceptance runner
uses temporary databases and synthetic media:

```powershell
.\.venv\Scripts\python.exe scripts\gui_acceptance\run_gui_acceptance.py --suite smoke --app newassetapp
.\.venv\Scripts\python.exe -m unittest tests.test_gui_acceptance_runner -v
```

Offscreen `QWidget.grab()` captures are not live headed-desktop acceptance.

## Known limitations

- Real headed-desktop interaction acceptance is incomplete.
- Normal Processing and Professional Review need complete manual walkthroughs.
- Some historical reports describe capabilities more optimistically than current
  executable behavior. Use `reports/CURRENT_PROJECT_STATUS.md` as the status baseline.
