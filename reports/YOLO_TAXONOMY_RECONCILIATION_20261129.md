# YOLO Taxonomy and Legacy Snapshot Reconciliation

## Registry decision

`TrainingDatasetStudio\registries\yolo_detector_v1.json` is the approved target registry:
`newassetapp_yolo_detector_v1`, schema version 1, 31 classes.
It already includes `fullbody_swimsuit` ID 17, `fullbody_bikini` ID 18,
`fullbody_clothed` ID 20, `fullbody_underwear` ID 22, `location_park` ID 27,
and `location_beach` ID 28. The v1 file, class list, checksum, and manual
annotation workspace registry snapshot remain unchanged.
The approved registry's `classes.sha256` identity is
`4ebcba6a94470324249c6c5d9b7b8f42a600ba80855107ad5e49e12e13775bfa`.

The preserved `yolo_detector_v2.json` exactly duplicates v1 IDs 0-30, then
adds a second `fullbody_bikini` at ID 31. This is not an independent approved
taxonomy change. It is an unapproved, superseded draft retained intact for
audit; it must not be used for exports, annotations, snapshots, or activation.
The draft file's own `status` string still says `approved_target_registry`;
that stale field is not authoritative and no runtime loader consults this
draft.
The new training export and correction targets continue to use v1.

The legacy mapping contract now targets v1. `location_outdoor` requires an
explicit choice of Park (27) or Beach (28); `fullbody_swim` requires an
explicit choice of Swimsuit (17) or Bikini (18). Lingerie maps to Underwear
(22), and Casual maps to Clothed (20). Legacy Topless and Bottomless map only
to the broader Bare detector target (21) where reviewed, while their separate
state values remain `topless` and `bottomless`. `action_event` and
`location_bed` remain unresolved.

At reconciliation time, no existing bundle, dataset snapshot, annotation
workspace, or training export referenced v2. The only code reference remaining
is the test that asserts v2 is a duplicate draft; the v2 JSON and this report
also name it for audit. There is no runtime v2 reference or v2-derived data.
The legacy mapping and all new YOLO annotation exports use v1.

## Legacy migration verification

- Snapshot: `training_source\imports\legacy_train_data\20261129T161648Z`
- Manifest: `<snapshot>\import_manifest.json`
- Manifest source root: `F:\My Tools\New folder\NewAssetApp\train_data`
- Destination payload root: `<snapshot>\payload`
- The manifest has no explicit `destination_root` field; the verified root is
  resolved from the manifest's containing snapshot directory.
- Source count: 8,104 files; copied payload count: 8,104 files
- Source bytes: 839,628,251; payload bytes: 839,628,251
- Missing: 0; extra: 0; mismatched: 0
- Manifest/source file records: 8,104; manifest/source hash or size
  mismatches: 0

An independent streaming SHA256 comparison matched every source file with
its corresponding payload file. The COPY + VERIFY manifest also records each
source-relative path, byte size, and SHA256. These results verify the original
files still match the immutable copy. This snapshot is a legacy archive, not a
normalized dataset export and not a training-readiness approval.

## Legacy detector identity

- File: `models\yolo\best.pt`
- Recorded SHA256: `57449664AA24427C703770AE155A361DA252F26BE4840242AAE95F3017DF58EA`
- Actual SHA256: `57449664AA24427C703770AE155A361DA252F26BE4840242AAE95F3017DF58EA`
- Result: exact match.
- Embedded checkpoint taxonomy: 32 classes, IDs 0-31, read from checkpoint EMA metadata.
- Embedded class names by ID: 0 `person`; 1 `face`; 2 `portrait_frame`;
  3 `boobs`; 4 `ass`; 5 `pussy`; 6 `legs`; 7 `action_event`;
  8 `pussy_cover_item`; 9 `ass_cover_item`; 10 `boobs_cover_item`;
  11 `leg_cover_item`; 12 `location_home`; 13 `location_class`;
  14 `location_office`; 15 `location_bathroom`; 16 `location_bar`;
  17 `location_outdoor`; 18 `location_bed`; 19 `fullbody_shower`;
  20 `fullbody_maid`; 21 `fullbody_nurse`; 22 `fullbody_uniform`;
  23 `fullbody_athletic`; 24 `fullbody_swim`; 25 `fullbody_lingerie`;
  26 `fullbody_work`; 27 `fullbody_casual`; 28 `accessory_footwear`;
  29 `fullbody_topless`; 30 `fullbody_bottomless`; 31 `fullbody_bare`.

`LEGACY_SUGGESTION_ONLY` pins the same SHA256 and all 32 ordered class names.
It retains original class IDs/names and does not compare or reinterpret them as
v1 IDs. NewAssetApp uses it only when no explicitly activated compatible
checkpoint is configured. Suggestions retain the checkpoint digest and
legacy model identity; human correction records use v1 targets. The suggestion
checkpoint is not activation-eligible. Existing explicit activation gates
remain in force.

Professional Review correction choices are constrained for Outdoor and Swim
legacy classes. Topless/Bottomless retain distinct structured state candidates
and source class provenance. GUI behavior is covered by targeted tests; a real
image inference/GUI acceptance run was not performed for this reconciliation.

## Studio test diagnosis

The formerly failing test was
`tests.studio.test_workflow.StudioWorkflowTests.test_corrections_versions_yolo_and_cnn_packages_and_cpu_dry_run`.

Its expected result is a completed CPU **dry-run** subprocess. It actually
failed before the subprocess started because the readiness gate treated a
dry-run as a training run:

The complete stack below was reproduced against the same disposable fixture
with the old readiness-gate semantics (force the dry-run call through the
real-training gate); it stops before creating a run or starting training:

```
Traceback (most recent call last):
  File "F:\My Tools\New folder\NewAssetApp\tests\studio\test_workflow.py", line 120, in test_corrections_versions_yolo_and_cnn_packages_and_cpu_dry_run
    run_key = manager.start(version, package_path, "newassetapp_yolo_detector_v1",
  File "<stdin>", line 9, in reproduce_old_readiness_gate
  File "F:\My Tools\New folder\NewAssetApp\TrainingDatasetStudio\studio\training.py", line 323, in start
    raise ValueError(
ValueError: Training is blocked until every selected dataset version meets minimum source-group coverage and media integrity: [{"blockers": ["source_group_minimum_not_met:5/100", "train_source_group_minimum_not_met:3/70", "validation_source_group_minimum_not_met:1/15", "test_source_group_minimum_not_met:1/15"], "version_id": 1}]
```

The test expects a completed CPU dry-run; under those old gate semantics its
actual result is the `ValueError` above. The final implementation's isolated
test result is **passed** (1 test), with the production-readiness threshold
still applied to non-dry-run training.

The fixture has 5 verified groups total (3 train, 1 validation, 1 test); it
does not meet the real-training thresholds. This was an incorrect application
of the production-readiness gate to a dry-run, not grounds to lower thresholds.
The gate now remains mandatory for actual training and is not applied to
`dry_run=True`, which does not train a model. Re-running the isolated test is
now successful: 1 test passed.

## Isolation

- NewAssetApp database:
  `F:\My Tools\New folder\NewAssetApp\data\newassetapp.sqlite3`
- NewAssetApp interpreter:
  `F:\My Tools\New folder\NewAssetApp\.venv\Scripts\python.exe`
- Studio database:
  `F:\My Tools\New folder\NewAssetApp\TrainingDatasetStudio\data\studio.sqlite3`
- Studio interpreter:
  `F:\My Tools\New folder\NewAssetApp\TrainingDatasetStudio\.venv\Scripts\python.exe`

Both configured database paths remain app-owned. No production DB migration,
model training, checkpoint activation, dependency installation, or data
deletion was performed.

## Final focused verification

- NewAssetApp taxonomy, correction UI, legacy loader/preflight, Fullbody state,
  export, and Studio handoff tests: 21 passed.
- NewAssetApp v1 training-source exporter tests: 2 passed.
- TrainingDatasetStudio isolated CPU dry-run test: 1 passed.
- The legacy correction handoff test confirms a human-selected Bikini is
  exported as v1 target ID 18 while the original `fullbody_swim` ID 24/name
  remains separately recorded.
- Topless and Bottomless remain state metadata under reviewed broad Bare
  target ID 21; their source class IDs/names and distinct state values are
  retained. They are not detector classes in v1.
