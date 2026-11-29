# Development

## Prerequisites

- Windows.
- Python 3.11 x64.
- Separate virtual environments for NewAssetApp and TrainingDatasetStudio.
- Installed dependencies from `requirements.txt` and local model assets as needed.

## Setup

Create the NewAssetApp environment:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Create the Studio environment separately under
`TrainingDatasetStudio/.venv` if it is not already present.

Do not install or update dependencies as part of an unrelated review or
documentation task.

## Launch

NewAssetApp:

```powershell
.\run_app.ps1
```

TrainingDatasetStudio:

```powershell
cd .\TrainingDatasetStudio
.\run_app.ps1
```

## Focused validation

Compile Python sources without importing optional ML dependencies:

```powershell
py -3.11 -m compileall -q app TrainingDatasetStudio scripts tests main.py model_setup.py
```

Run focused unittest modules only when dependencies are already available.
GUI acceptance can use the disposable Qt runner:

```powershell
.\.venv\Scripts\python.exe scripts\gui_acceptance\run_gui_acceptance.py --suite smoke --app both
```

## Safe development

- Never test against production databases or user media.
- Never train a model without explicit confirmation.
- Never modify legacy Girl Packer.
- Never rewrite historical taxonomy or remap labels silently.
- Preserve existing screenshots and reports.
- Do not commit secrets or runtime generated files.
