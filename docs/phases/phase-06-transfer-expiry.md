# Phase 06: Transfer Expiry

## Problem
`dispatch_transfer` rejected APPROVED transfers once the underlying
recommendation expired after 24 hours. Approval also left the original
recommendation expiry unchanged, so approval did not extend the window for
creating or dispatching a transfer.

## Change
- Removed only the recommendation-expiry check from `dispatch_transfer`; status,
  stock, safety-stock, and batch checks remain intact.
- On approval, `decide_recommendation` resets `expires_at` to
  `now + timedelta(hours=DEFAULT_EXPIRY_HOURS)`.
- `create_transfer` still rejects expired recommendations before creating a
  transfer. No schema, API, or frontend changes.

## Files
- `app/services/transfer.py`
- `app/services/redistribution.py`
- `tests/test_transfers.py`
- `docs/phases/phase-06-transfer-expiry.md`

## Tests
- Added four cases without modifying existing tests: expired recommendation
  dispatch succeeds; approval extends expiry by 24 hours; expired pending
  approval returns 409 and marks EXPIRED; expired recommendation dispatch still
  enforces safety stock.
- Before the fix: cases 1, 2, and 4 failed; case 3 passed.
- Final: `pytest -q` with PostgreSQL test URL: 102 passed, 0 skipped.
- `ruff check .` passed. Frontend lint exit 0 (existing warnings only), 41 tests
  passed, build succeeded.

## Known Limitations
An approved transfer reserves donor stock until dispatched or cancelled; the
recipient's need is not rechecked at dispatch.
