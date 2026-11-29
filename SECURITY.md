# Security Policy

## Reporting a vulnerability

No private security-reporting address or confidential issue channel is configured
in this repository. Do not publish a vulnerability, credential, private model,
dataset detail, or exploit publicly.

Before public disclosure, configure a private reporting channel owned by the
repository maintainer and add it here. Until that happens, the owner must define
a private route before a report is sent.

A responsible report should contain:

- The affected file, component, or workflow.
- A minimal reproduction and impact description.
- Relevant version or commit hash.
- The operating environment.
- Any logs or screenshots that do not expose private media or credentials.

Do not include secrets, private images, personal data, or complete production
databases in a report.

## Handling expectations

The repository owner should acknowledge a report promptly, assess reproducibility
and impact, prepare a fix, and coordinate disclosure. The repository has not
completed a security audit or certification.

No official supported-release policy is established until a release policy exists.
The current baseline is the repository `main` branch.

## Security boundaries

NewAssetApp and TrainingDatasetStudio are separate local applications with
separate databases and storage. Studio must not receive or change NewAssetApp
production state except through explicitly exported and validated bundles.

## Local data protection

- Treat source images, exports, crops, and training data as private data.
- Back up databases and media deliberately.
- Protect SQLite files and local storage directories with appropriate Windows
  account permissions.
- Do not commit runtime databases, media collections, logs, screenshots, or
  acceptance-test captures.
- Use disposable roots for GUI tests and lifecycle fixtures.

## Imported bundles and archives

Imported bundles are untrusted local inputs. Validate manifest structure, file
sizes, hashes, registry identities, source provenance, and media types. Reject
archives or bundles with traversal paths, absolute paths, mismatched destinations,
changed bundle hashes, or unexpected file types.

Archive extraction must remain under an explicitly resolved directory and must
not overwrite production paths. RAR handling has known limitations and must not
be bypassed by padding or duplicated data.

## Model, checkpoint, and training-data handling

Model weights and datasets may have proprietary, personal, or separate licensing
restrictions. Verify checkpoint provenance and hashes before use. Do not publish
or activate a model automatically. Real training requires explicit authorization;
dry-runs and trainer stubs must not create real runs.

## Secrets and logging

- Do not store API keys, tokens, passwords, or private endpoints in source.
- Do not publish local usernames or machine-specific absolute paths.
- Avoid logging database credentials, source-image content, and full bundle paths.
- Redact secrets and personal identifiers from screenshots and crash reports.
- An empty or placeholder API-key setting is not an active credential.

Adding a secret to `.gitignore` does not remove it from Git history.

## Backup and recovery

Retain verified backups of databases and source media before migrations or
bundle imports. Test recovery in a disposable location. Do not attempt data
recovery or history rewriting unless explicitly authorized.
