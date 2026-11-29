# Implementation Phase 0 Baseline

## Application identity

- NewAssetApp root: `F:\My Tools\New folder\NewAssetApp`
- NewAssetApp Python: `F:\My Tools\New folder\NewAssetApp\.venv\Scripts\python.exe`
- NewAssetApp data: `F:\My Tools\New folder\NewAssetApp\data`
- NewAssetApp database: `F:\My Tools\New folder\NewAssetApp\data\newassetapp.sqlite3`
- NewAssetApp training source: `F:\My Tools\New folder\NewAssetApp\training_source`

- TrainingDatasetStudio root: `F:\My Tools\New folder\NewAssetApp\TrainingDatasetStudio`
- Studio Python: `F:\My Tools\New folder\NewAssetApp\TrainingDatasetStudio\.venv\Scripts\python.exe`
- Studio data: `F:\My Tools\New folder\NewAssetApp\TrainingDatasetStudio\data`
- Studio database: `F:\My Tools\New folder\NewAssetApp\TrainingDatasetStudio\data\studio.sqlite3`

## Legacy checkpoint

- Path: `F:\My Tools\New folder\NewAssetApp\models\yolo\best.pt`
- SHA256: `57449664AA24427C703770AE155A361DA252F26BE4840242AAE95F3017DF58EA`
- Current status: verified legacy 32-class suggestion checkpoint; not active-compatible with v1/v2.

## Registries

- v1 remains unchanged at `TrainingDatasetStudio\registries\yolo_detector_v1.json`.
- v1 is the authoritative 31-class target registry for this workspace.
- v2 and the legacy mapping table were added under `TrainingDatasetStudio\registries`.

## Workspaces and data

- Existing manual YOLO workspace remains at `TrainingDatasetStudio\annotation_workspaces\yolo_detector_v1_manual`.
- Existing `train_data` remained untouched.
- Existing reports were retained and used for migration audit context.
- Legacy snapshot completed at `training_source\imports\legacy_train_data\20261129T161648Z`.
- Snapshot result: 8,104 source files, 8,104 copied files, zero copy failures.

## Safety and test status

- No model training was started.
- No checkpoint was overwritten or activated.
- No external dependencies were installed.
- Production databases were not used by focused test commands.
- `pytest` was unavailable in the NewAssetApp environment; focused verification is using `unittest`.
