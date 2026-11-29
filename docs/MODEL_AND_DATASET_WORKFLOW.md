# Model and Dataset Workflow

## Source review

NewAssetApp creates detections and human-review proposals. Effective boxes,
class corrections, confirmation, and training eligibility are retained as
provenance for later exports.

Professional Review is limited to YOLO detection and bounding-box evidence.
CNN classification decisions are not added to Professional Review.

## Training-source bundles

NewAssetApp exports immutable v4-capable Studio bundles under
`training_source/bundles/`. A bundle includes reviewed records, source hashes,
media references, task/model identities, original geometry, and correction
lineage. Bundle export is not dataset splitting or model training.

## Studio import

Studio validates:

- Bundle and manifest hashes.
- Registry identity and versions.
- Media existence and hashes.
- Source provenance.
- Task/model compatibility.
- Human confirmation and training eligibility.
- Target and class completeness.

Invalid records are quarantined or rejected according to the importer rules.

## Dataset lifecycle

1. Create a model/task-specific dataset.
2. Include only accepted, confirmed, eligible records.
3. Assign source groups to train, validation, or test splits.
4. Reject source leakage between splits.
5. Create and finalize an immutable version.
6. Recheck exact-version media and registry integrity.
7. Generate a package.

The default 70/15/15 policy is a source-group policy, but a dataset is not
production-ready merely because a disposable fixture passes.

## Readiness

Readiness is model/task independent. Shared-CNN heads share a model identity but
must have independent target readiness. Partial, pending, invalid, stale, and
duplicate targets remain excluded as specified by the implementation.

## Authorization

Real training requires explicit user confirmation and a finalized, exact dataset
package. Authorization independently rechecks readiness and package provenance.
A dry-run or stub does not create a real run.

## RAR limitation

RAR generation requires a valid RAR writer and a genuine archive that passes format,
integrity, contents, manifest, and hash validation. The archive itself must be at least
500,000,000 bytes (500 MB decimal). No padding, duplicate files, or alternate archive
substitution may be used to meet the minimum. Folder staging alone is not RAR readiness.
