# Phase 08a: Officer Record Scope

## Problem
Officers could read other facilities' inventory, forecasts and risk data by ID.

## Access rule
- Inventory Officers read only their assigned facility; non-officers unchanged.
- List routes force the officer's facility ID, including total counts; an
  officer without a facility or requesting another facility gets 403.
- By-ID and explanation routes return the route's existing 404 message for
  another facility's record.
- Risk explanations return null `feasible_donor_facility_id` and
  `feasible_donor_surplus` for officers.
- Consumption reporting uses `scoped_facility_id`, keeping its status codes
  and error messages.

## Change
Added `scoped_facility_id` and `ensure_facility_access` in `app/api/deps.py`
and applied them to inventory, transaction, forecast, risk-assessment and
explanation reads and consumption. Writes, redistribution, transfers,
dashboard, audit, analytics and frontend are unchanged.

## Files
- `app/api/deps.py`
- `app/api/routes/inventory.py`, `forecasts.py`, `risk.py`, `decision_support.py`
- `app/services/consumption.py`
- `tests/test_facility_scope.py`
- `docs/phases/phase-08a-officer-records.md`

## Tests
Added 7 API tests for officer scoping, absent facility, 404s, own-facility
200s, admin/manager visibility and donor hiding. Before the fix: 5 failed,
2 passed as expected. Final: `pytest -q` with PostgreSQL test URL: 114
passed, 0 skipped; `ruff check .` passed; frontend lint exit 0, 42 tests
passed, build passed.

## Known Limitations
Recommendations, transfers, dashboard, audit and analytics are still unscoped
(8b). The frontend still offers other facilities (8c).
