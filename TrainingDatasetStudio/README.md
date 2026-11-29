# TrainingDatasetStudio

TrainingDatasetStudio is an independent PySide6 application for importing
NewAssetApp bundles and managing model-specific dataset/training lifecycles.

## Independent workspace

Default paths are relative to `TrainingDatasetStudio/`:

- Entry point: `main.py`
- Database: `data/studio.sqlite3`
- Imported/cached media: `storage/`
- Generated packages and artifacts: `outputs/`
- Logs: `logs/`
- Import contracts: `contracts/`
- Active registries: `registries/`

Studio does not modify NewAssetApp's database or source-media collection.
Its imported decisions remain in Studio and are not written back to NewAssetApp.

## Launch

```powershell
cd .\TrainingDatasetStudio
.\run_app.ps1
```

Studio uses an independent `.venv` and should not be launched with the
NewAssetApp virtual environment.

## Import workflow

NewAssetApp creates immutable source bundles under the repository-root
`training_source/bundles/` directory. Studio validates and imports bundle
manifests, registries, media hashes, task identities, review states, and source
provenance.

Contract versions are stored under `contracts/`. Studio should import only
validated bundles; it must not treat arbitrary `output/` or legacy `train_data/`
files as authoritative reviewed records.

## Dataset lifecycle

- Create model/task-specific datasets.
- Select or accumulate confirmed, eligible records.
- Keep source-image hashes together across splits and, when membership is verified,
  keep every image from the same photoshoot together. Unknown memberships are not inferred.
- Create immutable dataset versions.
- Finalize versions after media, registry, target, class, and provenance checks.
- Generate Colab or shared-CNN packages.

The default split policy is a 70/15/15 source-group split, subject to explicit
implementation and readiness rules. Dataset finalization is not the same as
production readiness.

## Readiness and authorization

Readiness must be evaluated independently for YOLO, shared-CNN heads, broad
clothing, detailed clothing, and corruption tasks. Every selected finalized
version is rechecked for source-group minimums, media integrity, duplicate and
invalid targets, registry compatibility, package provenance, and file hashes
before real training authorization.

Training authorization requires explicit confirmation. A dry-run or trainer stub
must not create a real training run.

## YOLO registry

`registries/yolo_detector_v1.json` is the active 31-class Studio registry.
Historical or mismatched registries remain historical only and cannot become
approved current targets silently.

## Package and RAR status

Colab package generation validates package files and manifests. A staged folder is
not RAR-ready. A genuine `.rar` archive must be created with the existing WinRAR/RAR
writer and pass format, integrity, contents, manifest, and hash validation. Its actual
size must be at least 500,000,000 bytes (500 MB decimal). The latest legitimate
package was approximately 919 KB, below that archive minimum. Padding, duplicated
files, or substituting another archive format are not valid ways to satisfy it.

## Model artifacts

Studio records training runs and can export shared-model artifacts. Production
activation and automatic replacement/rollback are not implemented. Artifact
return/import workflows must preserve model identity and hash validation.

Shared-training resume is not implemented. New confirmed runs require a package
and finalized dataset version.

## Testing

Use the repository virtual environment or Studio's own environment only if all
dependencies are already present:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.studio.test_dataset_lifecycle -v
.\.venv\Scripts\python.exe scripts\gui_acceptance\run_gui_acceptance.py --suite smoke --app studio
```

The lifecycle report is not a claim of production readiness:

- [Lifecycle continuation report](../reports/TRAINING_DATA_LIFECYCLE_CONTINUATION.md)
- [Current project status](../reports/CURRENT_PROJECT_STATUS.md)
