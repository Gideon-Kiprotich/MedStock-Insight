# Phase 07: Dashboard Health

## Problem
Dashboard inventory health derived healthy pairs from the count of active
medicines, counted CRITICAL stockouts as both stockout and at risk, and
calculated in-transit transfers from the latest 20-item transfer list.

## Change
- Added `_classify_inventory_health` and classify each latest assessment once
  as stockout (`currently_out_of_stock` or inventory <= 0), else at risk for
  CRITICAL/HIGH/MEDIUM, else healthy. Both summary and facility summaries use
  these classification counts; per-level counts are unchanged.
- Added `not_assessed_count` to `DashboardInventoryHealth`, counting active
  facility/medicine inventory balances with no risk assessment, respecting
  facility and medicine filters but not the risk-level filter.
- Added a dedicated in-transit transfer query for summary and facility counts,
  independent of the 20-item recent list and `transfer_status` filter.
- Inventory health card now shows "A pairs assessed, B not assessed";
  `not_assessed_count` is optional in the TypeScript type.

## Files
- `app/services/dashboard.py`
- `app/schemas/dashboard.py`
- `tests/test_dashboard_health.py`
- `frontend/src/pages/DashboardPage.tsx`
- `frontend/src/types/api.ts`
- `frontend/src/test/dashboard-health.test.tsx`
- `docs/phases/phase-07-dashboard-health.md`

## Tests
- Added five backend cases and one frontend card test; all six failed before
  the code changes.
- Final: `pytest -q` with PostgreSQL test URL: 107 passed, 0 skipped.
- `ruff check .` passed. Frontend lint exit 0, 42 tests passed, build succeeded.

## Known Limitations
Figures come from saved assessments, which may be older than current stock.
