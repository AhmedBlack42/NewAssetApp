# Data and Storage

## NewAssetApp

Runtime data is local and typically stored under:

- `data/newassetapp.sqlite3`
- `logs/`
- `output/`
- `training_source/bundles/`

Source images remain separate from generated exports. The database stores
provenance and review metadata; it must not be assumed to contain a portable
copy of private source collections.

## TrainingDatasetStudio

Studio runtime data is local and typically stored under:

- `TrainingDatasetStudio/data/studio.sqlite3`
- `TrainingDatasetStudio/storage/`
- `TrainingDatasetStudio/outputs/`
- `TrainingDatasetStudio/logs/`

Studio imports copies or references that are validated into its own workspace.
Studio records imported decisions but does not write them back to NewAssetApp.

## Backups

Back up source media, databases, registry files, and any approved checkpoint
before migrations or destructive maintenance. Test recovery in a disposable
location.

Do not commit runtime databases or private media. Preserve existing migration
backups unless an explicit owner-approved cleanup is separate from normal work.

## Generated artifacts

Generated crops, exports, packages, logs, GUI screenshots, caches, and training
runs are ignored by default. Small intentional fixtures and source files must
remain trackable.

Model checkpoints and large training packages must not be committed unless they
have a deliberate repository, licensing, and size policy.
