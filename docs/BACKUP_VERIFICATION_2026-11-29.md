# BodyMaps backup verification — 2026-11-29

## Scope and result

The two Desktop folders `BodyMaps-git` and `BodyMaps-nninteractive` are worktrees of one shared Git repository, not independent clones. The authorized destination is public. No push was made to either BodyMaps-website remote. The existing destination `annotation-qa` branch was preserved; the local branch was published under a separate backup ref.

The final source-only additions include the active local development changes, annotation QA scripts/tests, 65 standalone experiment sources from external P1 folders and the v18 synthetic-run folder, nine custom analysis scripts, and a 467-file source-text archive of the older Desktop BodyMaps snapshot. The standalone-source archive contains 538 files in total across those three source collections (65 + 9 + 467). The older snapshot is kept under `annotation_qa/historical_sources/desktop_bodymaps_snapshot/` and is not the active app. Current project and historical source archive README files document the exclusions.

## Branches verified

At the source-code preservation push, these destination refs matched the following local heads:

| Destination ref | Commit |
|---|---|
| `local-noauth` | `e2b87ab806f1f67ca0ad92eaf84247fd6204d3c9` (source changes before this report's follow-up commit) |
| `nn-local-noauth` | `d2004615797c802e8e9b3460d01b828651999ff2` |
| `backup/college-2026-11/annotation-qa` | `84f2b26d8ac80ffb2e342edb2892849f455da262` |
| `annotation-qa-fresh` | `3e4e46ee012f73d9f937a83766105072a40fc57e` |
| `annotation-qa-main` | `c762ff20fa6b850aea64cc77fffaaa72d7348fc2` |
| `backup/pre-merge-3e4e46ee` | `3e4e46ee012f73d9f937a83766105072a40fc57e` |
| `nninteractive` | `e7b628e35c5d5654459f45f9782b6cda937012f4` (already present and identical) |
| `backup/recovered-localnoauth-wip-2026-11` | `5136a52ccb58d977c5673be427d77d4ce43ab690` (recovered local WIP/index snapshot) |
| `backup/recovered-annotation-qa-initial-2026-11` | `d959ea1d2f86dac1f1bc45de62d14fe6faf51ab3` (initial QA-toolkit commit; its source files are also represented in the active tree) |

The destination's pre-existing `annotation-qa` head was `e76602299a2df19b4343ef96f146adde74086638` and was not changed. A later verification fetch confirmed all listed destination refs matched their preservation commits. This report and recovery guide are committed on `local-noauth` after the first push; the branch's latest hash is the commit containing these documents.

## Checks

- Frontend focused Vitest files: 3 files, 42 tests passed.
- Frontend TypeScript project check: passed.
- nnInteractive backend focused tests: 26 passed.
- Main Flask local-catalog/auth tests: 96 passed when the development auth bypass was explicitly disabled for the test process. Without that test-only override, two expected-unauthenticated assertions see the local `.env` development bypass and return HTTP 200; no `.env` contents were printed or committed.
- `git diff --check` reports trailing whitespace retained in the historical source snapshot, a few extra blank lines at file ends, and Windows line-ending normalization warnings. No forbidden data files were staged.

## Local-only material

The Git commit audit excluded ignored environment files, the local SQLite database backup, GPU virtual environments, the synthetic MCP run output folder, all research data/results, and all model/checkpoint directories. A source file-extension audit found no staged NIfTI, DICOM, mask, prediction, CSV-result, database, model-weight, archive, or generated-image files. The source-text scanner found no credential-shaped literal in the copied Desktop snapshot; environment values were never read into output.

The remote branch-tree scan found only the tracked development/test/example environment filenames (`PanTS-Demo/.env.development`, `PanTS-Demo/.env.test`, `flask-server/.env.example`); a credential-shaped-literal scan found no matches. No ignored local `.env` or `.env.local` file was staged.

The local PanTS data and experiment outputs include unique scientific results that cannot be reconstructed from Git alone. CTs, labels, predictions, metrics, prompt histories, review panels, and checkpoints remain on the college computer and require a separately authorized secure backup. This public Git repository is not an approved destination for them.

## Recovery limits

This Git backup is sufficient to recover the committed development source and its branch structure. It is not sufficient by itself to recreate the working GPU/MCP environment or rerun real-data experiments: local datasets, checkpoint files, environment settings/credentials, and prior output artifacts are absent. See `COLLEGE_BACKUP_RECOVERY.md` for setup boundaries and recovery steps.




