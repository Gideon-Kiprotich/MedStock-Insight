# Phase 03: Forecast Freshness

## Problem
Forecast generation built history through today, so unrecorded recent days
became zero demand and pulled moving-average forecasts toward zero.

## Change
- `generate_forecast` finds the latest transaction on or before today across
  all transaction types, using `analysis_transaction_filter()`.
- Missing records raise the existing 422 insufficient-history error; records
  older than `MAX_DATA_AGE_DAYS = 7` raise a 422 naming the latest date.
- Training history ends at the latest record or yesterday, never today, and
  `training_end_date` records that end date.
- Forecasts predict `horizon + gap` steps and store only points after the gap,
  keeping forecast dates at today+1 through today+`horizon_days`.

## Files
- `app/services/forecasting.py`
- `tests/test_forecast_freshness.py`
- `docs/phases/phase-03-forecast-freshness.md`

## Tests
- Added seven SQLite freshness scenarios with a fixed `as_of` and 90-day
  history: stale records, 7/8-day boundary, missing recent days, today's
  partial record, Monday-random-forest alignment, QA exclusion, and no records.
- Before the fix: cases 1, 2, 3, 4, and 6 failed; case 7 passed; case 5 passed.
- Full suite with PostgreSQL test URL: 92 passed, 0 skipped.
- `ruff check .`: passed. Frontend lint exit 0, 38 tests passed, build succeeded.

## Known Limitations
Freshness is judged from any stock record, so receipts alone can hide missing
consumption entries. Previously saved forecasts are not checked for age.
