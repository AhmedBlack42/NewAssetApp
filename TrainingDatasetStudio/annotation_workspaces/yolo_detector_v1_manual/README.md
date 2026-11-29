# YOLO detector v1 manual annotation workspace

This workspace contains unreviewed source copies only. `labels/` starts empty; a missing
label is pending, not negative. Do not copy or remap the historical 32-class labels.

No X-AnyLabeling executable or package has been verified here, so GUI integration and
version-specific configuration remain unverified. For manual setup, open `images/` in
a compatible YOLO TXT annotation tool and use `metadata/classes.txt` as the exact
ordered 31-class list. Export matching-stem `.txt` files into `labels/`; do not create
final train/validation/test splits yet.

Record each annotation or review using its stable `image_id` from
`metadata/source_manifest.json`:

```powershell
.\.venv\Scripts\python.exe scripts\prepare_yolo_manual_annotation.py review-status `
  --workspace TrainingDatasetStudio\annotation_workspaces\yolo_detector_v1_manual `
  --image-id sha256-<full-image-sha256> --status annotated --reviewer "<name>"
```

After manually reviewing a non-empty label, use `--status reviewed`. A manually
confirmed image with no objects must have an empty `.txt` file and be recorded with
`--status reviewed_empty --confirm-empty`. The command validates labels, stores the
annotation hash and timestamp, and appends an audit event. A later label edit makes
the previous review stale. Missing labels and unreviewed labels do not enter a
finalized dataset.

No model inference or training is performed in this workspace.
