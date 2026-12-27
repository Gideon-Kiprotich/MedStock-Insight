# Phase 04: Forecast Age

## Problem
Risk and redistribution used the latest saved forecast regardless of age or
whether some of its daily points were already in the past.

## Change
- Added `MAX_FORECAST_AGE_DAYS = 3` and `usable_forecast_points(db, run, today)`
  in `risk.py`; it rejects forecasts generated more than 3 days ago and returns
  only points dated today or later.
- `generate_risk_assessment` uses that helper with
  `today = assessment_date or date.today()`.
- Redistribution `_forecast_points` uses the same helper, slices the first
  planning horizon points, and allows older forecasts by reducing the required
  point count by their age.
- Existing stale and insufficient-point errors are preserved; no schema, API,
  frontend, or experiment changes.

## Files
- `app/services/risk.py`
- `app/services/redistribution.py`
- `tests/test_forecast_age.py`
- `docs/phases/phase-04-forecast-age.md`

## Tests
- Added six forecast-age scenarios reusing `redistribution_support` fixtures,
  rewriting existing runs and points in place.
- Before the fix: cases 1–5 failed; case 6 passed.
- Full suite with PostgreSQL test URL: 98 passed, 0 skipped.
- `ruff check .`: passed. Frontend lint exit 0, 38 tests passed, build succeeded.

## Known Limitations
Saved risk assessments and recommendations are not re-checked for forecast
age; forecasts must be regenerated one facility and medicine at a time.
