# Phase 11: Correct Demand on Stockout Days

## Problem
`build_daily_consumption` returned zero or partial recorded consumption on days when
stock ran out. Forecast training and evaluation treated those records as real demand,
underestimating demand and distorting holdout metrics.

## Change
- Added `build_demand_series()` returning dates, corrected values and censored flags.
  `build_daily_consumption` remains the raw recorded-consumption series.
- End-of-day balance for each day is reconstructed from the current
  `InventoryBalance` minus the signed sum of all later ledger movements, including
  `QA-` movements. A day is censored when that reconstructed balance is `<= 0`;
  if no balance row exists, no day is censored.
- Censored day values use
  `max(observed, mean(last 28 uncensored days before it))`. With no earlier
  uncensored day, the observed value is kept. History is read before the requested
  training window when needed, and later days are never used.
- `generate_forecast` trains on corrected values while retaining the raw
  "7 non-zero days" check. It stores `stockout_days_corrected` on the forecast run.
- `evaluate_series` accepts optional `censored` flags. Censored holdout days still
  supply corrected lag history but are excluded from MAE/RMSE/WAPE, observation
  count and the minimum non-zero holdout check.
- Forecast evaluation API, aggregate network evaluation and
  `scripts/verify_phase11.py` use the corrected series and flags. The saved network
  evaluation context now includes the flags and its version is `evaluation-1.1`
  (the experiment fingerprint therefore also changes).
- Added nullable integer `forecast_runs.stockout_days_corrected` via Alembic
  revision `20261228_stockout_demand` (down revision `20261228_lead_time`).
  The forecast API returns the field.
- The Forecasts page shows
  `N stockout days adjusted in training data` when the selected run's corrected
  stockout-day count is greater than zero.
- Follow-up fix: `generate_forecast` skips the out-of-date rejection when an
  `InventoryBalance` row exists with `quantity_on_hand <= 0` (a ledger record must
  still exist), and ends the training series at yesterday rather than the latest
  record so empty out-of-stock days are included, censored and estimated. Positive
  stock and missing balance rows keep the existing stale-record rejection.

## Files
- `app/services/forecasting.py`
- `app/models/core.py`
- `app/schemas/forecasts.py`
- `app/services/analytics.py`
- `app/api/routes/decision_support.py`
- `scripts/verify_phase11.py`
- `alembic/versions/20261228_stockout_demand.py`
- `frontend/src/types/api.ts`
- `frontend/src/pages/ForecastsPage.tsx`
- `tests/test_stockout_demand.py`
- `tests/test_stockout_forecast.py`
- `frontend/src/test/stockout-demand.test.tsx`

## Tests
Added backend tests for:
- end-of-day reconstruction with receipts, adjustments, transfers and `QA-` rows
- partial-day stockout, long stockout, stockout at the start of history and no
  balance row
- a real zero with stock on hand staying zero
- later data changes not affecting an earlier estimate
- censored holdout days excluded from scoring but still supplying lag history
- forecast after a stockout being higher than raw moving-average values (MA7)
- API `stockout_days_corrected` field and saved evaluation flags/version
- follow-up: empty out-of-stock days forecast succeeds with censored empty days and
  positive predicted demand; risk assessment on that run succeeds and is `CRITICAL`;
  positive stock with old records and no balance row with old records are rejected

Added frontend tests for the adjusted-stockout-days message showing when above zero
and staying hidden at zero.

Failing first before implementation:
- Backend: `tests/test_stockout_demand.py` failed collection with
  `ImportError: cannot import name 'build_demand_series' from 'app.services.forecasting'`.
- Frontend: `frontend/src/test/stockout-demand.test.tsx` had 1 failed and 1 passed
  (`Unable to find an element with the text: 3 stockout days adjusted in training data`).
- Follow-up: `tests/test_stockout_forecast.py` had 2 failed and 2 passed; both
  out-of-stock forecast tests failed with `422: Stock records are out of date`,
  while the positive-stock and no-balance rejection tests passed.
No existing tests were edited.

## Verification
- `MEDSTOCK_POSTGRES_TEST_URL=... pytest -q`: 149 passed, 1 warning
- `pytest -q` without PostgreSQL test URL: 145 passed, 4 skipped, 1 warning
- `ruff check .`: passed
- `npm --prefix frontend run lint`: passed (existing warnings only)
- `npm --prefix frontend test`: 10 files, 55 tests passed
- `npm --prefix frontend run build`: passed
- PostgreSQL migration on a disposable `phase11_` database: upgrade to head created
  nullable integer `forecast_runs.stockout_days_corrected`; downgrade to
  `20261228_lead_time` removed it; re-upgrade and downgrade to base both succeeded.

## Known Limitations
- The corrected value is an estimate of demand on stockout days, not true demand.
- Partial stockouts that end the day with stock on hand are not detected, so those
  days retain their recorded consumption.
- With no earlier uncensored day, or without an `InventoryBalance` row, the observed
  value is used unchanged.
- Reconstructed balances assume the ledger movements and maintained current
  `InventoryBalance` are consistent.
