# Contributing

## Project boundaries

NewAssetApp and TrainingDatasetStudio are separate applications. Preserve their
database, storage, configuration, and responsibility boundaries.

Legacy Girl Packer is read-only historical reference material. Never modify,
move, reformat, or treat it as active source code.

## Development environment

- Use Windows and Python 3.11 x64 where the repository is documented.
- Use the appropriate application virtual environment.
- Do not install or update dependencies without approval.
- Keep runtime databases, media, exports, model weights, and screenshots out
  of application source changes.

## Code organization

- NewAssetApp entry and GUI: `main.py`, `app/`.
- NewAssetApp tests: `tests/`.
- Studio entry and implementation: `TrainingDatasetStudio/main.py`,
  `TrainingDatasetStudio/studio/`.
- Registries, taxonomy, and import contracts: `data/` and
  `TrainingDatasetStudio/`.
- GUI acceptance: `scripts/gui_acceptance/`.

## Tests

Run the smallest relevant focused test or syntax check. Use disposable databases,
media, and output roots. Offscreen Qt captures must not be presented as headed
desktop acceptance.

Do not run the broad suite for documentation-only changes. Never run migrations
against production databases or user datasets.

## Database and migration safety

- Inspect migrations and test against disposable databases.
- Preserve historical migration behavior.
- Never silently change media hashes, source identity, or split assignments.
- Do not alter production databases as part of a documentation task.

## Data, models, and training

- Never train models without explicit authorization.
- Never use padding or duplicate data to meet package-size requirements.
- Never activate or replace a production checkpoint silently.
- Preserve package and checkpoint hashes.
- Do not modify taxonomy registries or historical label mappings without a
  separate explicit implementation decision.

## Pull requests

- Keep changes surgical and describe the verification performed.
- Include a diff summary and test commands.
- Preserve existing screenshots and reports unless explicitly requested.
- Do not stage, commit, push, or publish automatically.
- Document known limitations instead of overstating readiness.

## Documentation

Update directly relevant README or architecture documentation with code changes.
Do not duplicate status reports across multiple documents. Mark unverified claims
as not verified rather than inferring production readiness from fixtures.
