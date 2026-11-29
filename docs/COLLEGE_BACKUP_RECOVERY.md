# BodyMaps development recovery guide

Last verified: 2026-11-29. This repository is a public development backup. It intentionally does not contain PanTS CTs, labels, masks, candidate predictions, review images, model weights, user databases, or local environment files.

## Restore the development worktrees

Clone the authorized repository and check out the frontend/development branch:

```powershell
git clone https://github.com/jayshreek2511-cloud/BodyMaps-git.git BodyMaps-git
cd BodyMaps-git
git fetch --all
git switch local-noauth
```

The `local-noauth` branch contains the local frontend controls, local development authentication, candidate display integration, and annotation QA source. To work with the separate nnInteractive backend changes at the same time, create a second worktree:

```powershell
git worktree add -b nn-local-noauth ..\BodyMaps-nninteractive origin/nn-local-noauth
```

The historical `annotation-qa` topic branch is preserved as `backup/college-2026-11/annotation-qa`; it was not pushed over the destination's existing `annotation-qa` branch. Other preserved refs are listed in `BACKUP_VERIFICATION_2026-11-29.md`.

## Frontend and Flask setup

Use Node.js/npm compatible with the committed Vite project and Python 3.11 for the Flask backend. The exact dependency manifests are `PanTS-Demo/package.json`, `flask-server/requirements.txt`, `annotation_qa/requirements.txt`, and the sanitized `flask-server/.env.example`.

In one terminal, create a Python environment, install `flask-server/requirements.txt`, copy `flask-server/.env.example` to the ignored `flask-server/.env`, and set local-only dataset/database/service configuration there. Add `PANTS_PATH` locally (it is not listed in the example template); never commit this file. Start from `flask-server` with `python app.py`; the development app should remain bound to loopback. Never copy credentials or private environment files into Git.

In a second terminal, install frontend dependencies from `PanTS-Demo` with the package manager and lockfile available in that checkout, then run `npm run dev -- --host 127.0.0.1 --port 5173` (or the project's equivalent). The frontend checks are `npm run typecheck` and `npm test`.

For local PanTS catalog use, set `PANTS_PATH` to an authorized local data root containing `metadata.xlsx`, `image_only/PanTS_########/ct.nii.gz`, and `mask_only/PanTS_########/combined_labels.nii.gz`. The repository does not contain those files. Case availability depends on what has been separately and lawfully provisioned on the computer.

Optional local auto-sign-in is development-only. If needed, use `DEV_BYPASS_AUTH=1` and `FLASK_DEBUG=1` in the ignored Flask environment file and `VITE_DEV_BYPASS_AUTH=true` in ignored frontend development configuration. Keep the backend on loopback, never use these settings in a production deployment, and do not reuse a local database backup on another computer without authorization.

## nnInteractive and Codex/MCP

The BodyMaps backend dependency manifest pins `nninteractive-client==2.6.0`; the root README describes the separate model service and its local URL setting. The model server, GPU runtime, checkpoint files, and API credentials are not in this repository. Recreate them only from the appropriate official package/model instructions and authorized local checkpoints. Confirm client/server versions and initial-mask support with a synthetic volume before processing research scans.

P1-specific services and the experimental initial-mask MCP extension are preserved in `flask-server/services/` and `annotation_qa/historical_sources/`. Codex MCP registration and its credentials live in the user's local Codex configuration and are intentionally not backed up here. Re-register MCP tools through Codex's supported settings on the new computer; enter any credential locally and never place it in this repository.

## Annotation QA and experiment code

The active annotation QA scripts and tests are in `annotation_qa/`. The `historical_sources/` tree contains source-only copies from the older desktop project, standalone experiment folders, and local analysis scripts. Each archive README describes exclusions and limitations. These copies preserve code, not experiment state.

Many scripts expect local CSVs, CTs, masks, predictions, model checkpoints, or output directories and contain workstation-specific paths. Before rerunning a script, inspect its arguments and paths, point it to an authorized data copy, and choose a new output directory. Do not assume a script's existence means an experiment completed. Research outputs and previous metrics are not reproducible from source alone.

All automated correction candidates remain `REVIEW_REQUIRED` unless independent human validation says otherwise. Dice against an existing annotation measures agreement with that reference, not anatomical correctness.

## What this Git backup can and cannot restore

Git restores the committed source, tests, preserved branch history, and sanitized setup notes. It does not restore the local CT/label datasets, model checkpoints, MCP/API credentials, SQLite database, ignored `.env` files, generated review packages, unique research outputs, or the installed GPU environment. Those require a separate approved, access-controlled backup or re-provisioning process. Keep sensitive research artifacts on approved storage; do not upload them to this public repository.

