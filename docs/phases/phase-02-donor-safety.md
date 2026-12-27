# Phase 02: Redistribution Donor Safety

## Problem
Redistribution positions used end-of-horizon stock, so late deliveries made
donors look surplus-rich despite earlier stockouts and hid recipient shortages.

## Change
- `calculate_stock_position` accepts `lowest_projected` and calculates surplus
  and shortage from the lowest projected stock; end inventory stays end-based.
- `_confirmed_incoming_stock` returns `(date, quantity)` pairs; `_get_position`
  passes their total and uses `calculate_risk(...).minimum_projected_stock`.
- `source_keeps_safety_stock` compares recommended quantity with donor
  available surplus.
- `CALCULATION_VERSION` is `redistribution-1.2`; scenario `VERSION` is
  `scenario-1.1`; scenario positions use lowest projected stock.
- Rewrote the scenario explanation and added the surplus/shortage helper line.

## Files
- `app/services/redistribution.py`
- `app/services/experiments.py`
- `frontend/src/pages/RedistributionPage.tsx`
- `tests/redistribution_support.py`
- `tests/test_redistribution_commitments.py`
- `tests/test_redistribution_trajectory.py`
- `tests/test_phase10.py`
- `tests/test_hardening.py`
- `docs/phases/phase-02-donor-safety.md`

## Tests
- Moved shared fixtures into `tests/redistribution_support.py` and added six
  14-day trajectory scenarios.
- Before the fix: 5 trajectory cases failed (1, 2, 3, 5, 6); case 4 passed.
- Full suite with PostgreSQL test URL: 85 passed, 0 skipped.
- `ruff check .`: passed. Frontend lint exit 0, 38 tests passed, build succeeded.

## Known Limitations
Approval and dispatch check only current stock, not the projection. Saved
`scenario-1.0` scenarios can no longer be replayed.
