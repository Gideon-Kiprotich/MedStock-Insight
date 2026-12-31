# Phase 15: Refresh All Forecasts and Risk Assessments

## Problem
Administrators and Supply Chain Managers could only generate forecasts and risk
assessments one facility-medicine pair at a time. This phase adds a permissioned,
auditable bulk refresh for every active facility-medicine pair that has a policy,
with progress visible on the Risk page and safe continuation when individual
pairs fail.

## Change
- Added `RefreshJob`/`RefreshJobStatus` (`running`, `completed`, `failed`) and
  the `refresh_jobs` table via Alembic revision `20261231_refresh_jobs`
  (`down_revision = "20261228_open_transfers"`), including a partial unique
  index `uq_refresh_jobs_running` on `status = 'running'` for both PostgreSQL and
  SQLite. The migration upgrades and downgrades cleanly on PostgreSQL.
- Added `app/services/refresh.py`:
  - `create_refresh_job` resolves eligible distinct pairs with active facility
    and medicine, defaults the model to `MOVING_AVERAGE_7D` and horizon to the
    system setting, marks stale running jobs failed after 10 minutes without an
    update, records start audit, and converts the running-job unique constraint
    violation to HTTP 409.
  - `run_refresh_job` opens its own session, updates a heartbeat before each
    pair, calls the same `generate_forecast` and `generate_risk_assessment`
    service functions with a fixed 90-day lookback, commits forecast + risk +
    progress together, and on a pair failure rolls back that pair's changes,
    records the pair IDs and reason, and continues.
  - Conditional updates check `status = 'running'` so a worker stops if its job
    is no longer running. Completion writes a finish audit event.
  - `launch_refresh_worker` executes the job in a daemon background thread with
    its own database session.
- Added optional `commit: bool = True` to `generate_forecast` and
  `generate_risk_assessment`; default behavior is unchanged, while the refresh
  worker uses `commit=False` for per-pair atomicity.
- Added `POST /api/v1/refresh-jobs` (202, 409 if running) and
  `GET /api/v1/refresh-jobs/latest` (latest job progress), restricted to
  `ADMINISTRATOR` and `SUPPLY_CHAIN_MANAGER`. Requests accept `model`/`model_code`
  and `horizon`/`horizon_days` aliases. Audit actions are
  `REFRESH_JOB_STARTED` and `REFRESH_JOB_FINISHED` on entity type `refresh_job`.
- Updated the Risk page with a "Refresh all" button and confirmation dialog
  containing model and horizon choices, a progress line
  (`processed of total, failed failed`), failure reasons, polling, table reload
  on completion, and resume of a running or latest job after reload. The control
  is hidden from Inventory Officers.

## Files
- `app/models/core.py`
- `app/services/refresh.py` (new)
- `app/services/forecasting.py`
- `app/services/risk.py`
- `app/schemas/refresh.py` (new)
- `app/api/routes/refresh_jobs.py` (new)
- `app/main.py`
- `alembic/versions/20261231_refresh_jobs.py` (new)
- `frontend/src/types/api.ts`
- `frontend/src/api/client.ts`
- `frontend/src/pages/StockoutRiskPage.tsx`
- `tests/test_refresh_jobs.py` (new)
- `tests/test_refresh_postgres.py` (new)
- `tests/test_refresh_fix.py` (new, follow-up fix)
- `frontend/src/test/refresh-jobs.test.tsx` (new)
- `docs/phases/phase-15-refresh-all.md` (this file)

No existing tests were edited.

## Tests
New backend tests cover:
- administrator and supply-chain-manager access plus officer/anonymous rejection
- default model and system-settings horizon, explicit overrides, 202/409
- one failing pair does not stop the run and counts/reasons are correct
- failed pair rolls back its forecast run, points, and risk assessment
- stale running job recovery before a new start, including finish audit
- worker stops when its job is no longer running
- start and finish audit entries with job state
- two concurrent HTTP starts on PostgreSQL yield one 202 and one 409 (using a
  disposable `phase11_` schema/database)

New frontend tests cover confirmation/model/horizon start, resumed running
progress after reload, failure reasons, polling to completion with table reload,
and hiding the control from Inventory Officers.

Failing-first before implementation:
```text
# tests/test_refresh_jobs.py and tests/test_refresh_postgres.py
ImportError: cannot import name 'RefreshJob' from 'app.models.core'
ERROR collecting tests/test_refresh_jobs.py
ERROR collecting tests/test_refresh_postgres.py
2 errors in collection

# frontend/src/test/refresh-jobs.test.tsx
Tests  3 failed | 1 passed (4)
Unable to find role="button" and name "Refresh all"
Unable to find an element with the text: 120 of 248, 3 failed
```

Follow-up fix failing-first (`tests/test_refresh_fix.py`) before the fix:
```text
tests/test_refresh_fix.py:89: in test_latest_recovers_stale_running_job_and_allows_new_start
    assert body["status"] == "failed"
E   AssertionError: assert 'running' == 'failed'

tests/test_refresh_fix.py:143: in test_operational_random_forest_defaults_to_single_job_and_keeps_values
    assert signature(forecasting._random_forest_predict).parameters["n_jobs"].default == 1
E   AssertionError: assert -1 == 1

2 failed, 1 passed
```

Test counts after implementation:
- Backend full suite with `MEDSTOCK_POSTGRES_TEST_URL`: **203 passed**
  (includes 11 SQLite refresh tests, 1 PostgreSQL concurrent-start test, and
  3 follow-up fix tests).
- Frontend full suite: **61 passed** across 12 test files (4 new refresh tests).

## Verification Results
- `uv run ruff check .`: passed.
- `MEDSTOCK_POSTGRES_TEST_URL=... pytest -q`: 200 passed.
- `npm --prefix frontend run lint`: passed (pre-existing warnings only).
- `npm --prefix frontend test`: 61 passed.
- `npm --prefix frontend run build`: passed.
- SQLite partial unique index manually confirmed to reject a second running job.
- PostgreSQL migration on disposable
  `phase15_refresh_migration_20261231`:
  - `alembic upgrade head` created `refresh_jobs`, indexes, check constraint,
    and foreign key.
  - `alembic downgrade 20261228_open_transfers` removed the table.
  - `alembic upgrade head` recreated the table and
    `uq_refresh_jobs_running ... WHERE status = 'running'`.

### Full Refresh Timings
Timed synchronously against a freshly migrated and seeded disposable PostgreSQL
database `medstock_phase15_timing_20261231` (seeded with
`scripts/seed.py --as-of 2026-12-31`, 248 eligible policies), default system
horizon 30 days and fixed 90-day lookback:

| Model | Horizon | Total | Succeeded | Failed | Wall time |
|---|---:|---:|---:|---:|---:|
| `MOVING_AVERAGE_7D` | 30 | 248 | 248 | 0 | 33.724 s |
| `RANDOM_FOREST` | 30 | 248 | 248 | 0 | 1290.708 s (~21.5 min) |

The Random Forest run is dominated by training and evaluating a 200-tree model
for each pair and is therefore much slower than the moving-average run.

## Follow-up Fix: Stale Recovery on Latest and Random Forest `n_jobs`
### Problem
After a server restart, a running refresh job could remain `running` until
another job was started; opening the Risk page only called
`GET /api/v1/refresh-jobs/latest`, so the stale job stayed stuck and the Refresh
all button stayed disabled. Separately, the operational Random Forest forecast
path defaulted to `n_jobs=-1`, which was much slower for the small per-pair
series than single-job execution.

### Change
- `GET /api/v1/refresh-jobs/latest` now calls `recover_stale_jobs(db)` before
  reading the latest job, so a job with no update for 10+ minutes is marked
  failed (with a finish audit event) and the UI/button can proceed. Fresh
  running jobs remain unchanged.
- The operational Random Forest helpers `_random_forest_predict` and
  `_forecast_result` now default `n_jobs` to `1` instead of `-1`.
- Added `tests/test_refresh_fix.py` covering stale recovery via latest (followed
  by a successful new start), fresh-running-job preservation, and identical
  Random Forest forecast values/bounds/MAE between `n_jobs=-1` and `n_jobs=1`
  plus default assertions.

### Verification of Fix
- Backend: **203 passed** with `MEDSTOCK_POSTGRES_TEST_URL`.
- `ruff check .`: passed.
- Frontend lint, tests (**61 passed**), and build: passed.

### Random Forest Timing Before/After
Timed synchronously on the same disposable seeded PostgreSQL database
`medstock_phase15_fix_timing_20261231` (seeded with
`scripts/seed.py --as-of 2026-12-31`, 248 eligible policies), default horizon 30
days, fixed 90-day lookback:

| Setting | `n_jobs` | Total | Succeeded | Failed | Wall time |
|---|---:|---:|---:|---:|---:|
| Before | `-1` | 248 | 248 | 0 | 1541.200 s (~25.7 min) |
| After | `1` | 248 | 248 | 0 | 521.694 s (~8.7 min) |

The `n_jobs=1` change was retained because it reduced runtime by about 66%
(2.95× faster) while producing identical forecast values.

## Known Limitations
- The implementation assumes a **single server process**. Background workers run
  as daemon threads inside the API process; the partial unique index still
  prevents two running jobs in a shared database, but deployment with multiple
  API worker processes or restarts during a job is outside this phase's design.
- Stale recovery relies on the 10-minute `updated_at` heartbeat and sends no
  explicit cancel signal to an old thread beyond its conditional-update stop
  checks.
- The fixed 90-day lookback and model/horizon are not configurable per job beyond
  the two model choices and horizon selector; there is no automatic retry for
  failed pairs.
- Historical forecast runs and risk assessments are retained (new rows are
  appended), so a full refresh increases database volume by design.
