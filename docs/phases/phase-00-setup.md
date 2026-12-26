# Phase 00: Repository Setup

## Problem

The repository lacked a phase-based workflow, CI checks, and clean tracking of
generated files. The engineering skill also used an outdated project title.

## Change

- Added repository setup and workflow guidance in `AGENTS.md` and recorded the
  branch/commit workflow for phases.
- Stopped tracking generated `egg-info` and `.antigravitycli` artifacts and
  added them to `.gitignore`.
- Updated the academic project title in the engineering skill.
- Added GitHub Actions CI for backend checks with PostgreSQL 17 and frontend
  lint, tests, and build.
- Verified the PostgreSQL hardening tests against a disposable `phase11_test`
  database.

## Files

- `AGENTS.md`
- `.gitignore`
- `.agents/skills/medstock-engineering/SKILL.md`
- `.github/workflows/ci.yml`
- `docs/phases/phase-00-setup.md`
- Removed from tracking: `medstock_insight_backend.egg-info/`,
  `.antigravitycli/`

## Tests

- `pytest -q` with `MEDSTOCK_POSTGRES_TEST_URL` pointing to a disposable
  PostgreSQL `phase11_test` database.
- `ruff check .`
- Frontend: `npm run lint`, `npm test`, `npm run build`.

## Verification Results

- `pytest -q`: 67 passed, 3 skipped without the PostgreSQL test URL.
- `pytest -q` with PostgreSQL: 70 passed, 0 skipped.
- `ruff check .`: all checks passed.
- Frontend lint: exit 0 (warning-only output).
- Frontend tests: 4 files passed, 38 tests passed.
- Frontend build: succeeded; existing Vite chunk-size warning remains.

## Known Limitations

- Frontend lint retains existing React hook warnings.
- The Vite build retains the existing large-chunk warning.
- PostgreSQL race tests require an explicitly configured disposable local
  database; they are skipped by default.
