# Phase 01: Redistribution Over-Commitment

## Problem
Redistribution position calculations ignored open recommendations and active
transfers. A destination's shortage could be recommended more than once, and a
donor's stock could be promised to multiple destinations.

## Change
- Added a SQL-based helper for per-facility, per-medicine `committed_in` and
  `committed_out`.
- Open recommendations are unexpired `PENDING_REVIEW` or `APPROVED`
  recommendations with no active or completed transfer.
- Counted approved transfers out and in; counted in-transit transfers only as
  committed-in because source stock is already reduced.
- Updated `calculate_stock_position` and `_get_position` to deduct commitments
  from the base position and separate surplus from committed-in supply.
- Locked the medicine row during recommendation generation to serialize
  concurrent requests.
- Set `CALCULATION_VERSION` to `redistribution-1.1` and clarified the
  no-shortage error message.

## Files
- `app/services/redistribution.py`
- `tests/test_redistribution_commitments.py`
- `tests/test_postgres_hardening.py`
- `docs/phases/phase-01-over-transfer.md`

## Tests
- Added commitment scenarios covering repeated generation, dispatch, second
  destinations, partial dispatch, cancelled transfers, rejected/expired
  recommendations, and incoming in-transit transfers.
- Added a PostgreSQL concurrency test for simultaneous recommendation
  generation for one destination.
- Before the fix: 6 new tests failed; rejected/expired and incoming-transfer
  tests passed.

## Verification Results
- `pytest -q` with PostgreSQL test URL: 79 passed, 0 skipped.
- `ruff check .`: all checks passed.
- Frontend lint: exit 0 (existing warnings only).
- Frontend tests: 4 files, 38 tests passed.
- Frontend build: succeeded (existing chunk-size warning).

## Known Limitations
Risk assessments, scenarios, and analytics do not yet count commitments. A
cancelled transfer holds the quantity until the associated recommendation
expires.
