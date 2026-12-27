# Phase 08b: Officer Network Scope

## Problem
Officers could read other facilities' network data across several endpoints.

## Change
- Moved `scoped_facility_id` and `ensure_facility_access` unchanged to
  `app/services/access.py`; added source-or-destination helpers there, so no
  service imports from `app.api`.
- Recommendations/transfers: officers list only source-or-destination rows,
  with matching totals combined with existing filters; unrelated by-ID reads
  and recommendation explanations return the existing 404.
- Dashboard scopes `facility_id`; audit officers see only own entries and
  another `user_id` gets 403.
- Officers get 403 on redistribution surplus/shortages, forecast evaluation,
  its aggregate and decision analytics.
- Scenarios: officer POST for another facility gets 403 and GET of another
  facility's scenario gets 404. Officer responses clear donor context and
  donor fields, set recommended quantities to 0 and
  `differences.feasible_donor` to `"Unchanged"`, and append the donor
  explanation. Saved records are unchanged.

## Files
- `app/services/access.py`, `app/services/experiments.py`
- `app/api/deps.py`
- `app/api/routes/` (`redistributions`, `transfers`, `audit`, `dashboard`, `experiments`, `decision_support`, `forecasts`, `inventory`, `risk`)
- `app/services/consumption.py`
- `tests/test_officer_network_scope.py`
- `docs/phases/phase-08b-officer-network.md`

## Tests
Added 9 API tests for list/ID scope, dashboard, audit, five restricted
endpoints, scenario redaction and admin/manager visibility. Before the fix:
7 failed, 2 passed as expected. Final: `pytest -q` with PostgreSQL test URL:
123 passed, 0 skipped; `ruff check .` passed; frontend lint exit 0, 42 tests
passed, build passed.

## Known Limitations
The frontend still shows officers pages and options that now return 403 (8c).
