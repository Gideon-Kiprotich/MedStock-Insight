# Phase 09: Reject Future-Dated Stock Transactions

## Problem
The API accepted receipt, consumption and adjustment transactions dated after
today.

## Change
- `record_inventory_transaction` rejects `transaction_date > date.today()` with
  HTTP 422 `"Transaction date cannot be in the future"` before locking rows or
  writing balances, ledger entries or audit events.
- `ConsumptionLogPage` record dialog date input now has `max` set to today via
  `inputDate`; no schema, endpoint or other page changes.

## Files
- `app/services/inventory.py`
- `frontend/src/pages/ConsumptionLogPage.tsx`
- `tests/test_transaction_dates.py`
- `frontend/src/test/transaction-date.test.tsx`, this phase document

## Tests
Added backend tests for future-dated receipts and consumption rejected with 422
and no balance/ledger changes, and today/yesterday accepted; added frontend test
for the record dialog date input's `max` attribute. Before the fix: backend
2 failed, 1 passed; frontend 1 failed as expected. No existing tests edited.

## Verification
- `pytest -q` with `MEDSTOCK_POSTGRES_TEST_URL`: 126 passed, 1 warning, 0 skipped
- `ruff check .`: passed
- `npm run lint`: passed (existing warnings only)
- `npm test`: 8 files, 50 tests passed
- `npm run build`: passed
## Known Limitations
"today" is the server's local date, so a deployed server must run in
Africa/Nairobi time.
