# Phase 05: Inventory Transaction Form

## Problem
The Inventory page omitted `transaction_date` when recording a movement, so the
API rejected submissions with 422. Errors also rendered in a page banner
behind the open dialog and quantity only allowed whole numbers.

## Change
- Moved `inputDate` (local `YYYY-MM-DD`) to `src/utils/date.ts` and imported it
  in both Inventory and Consumption Log pages.
- Added a required "Transaction Date" field to the Inventory dialog, defaulting
  and resetting to today when opened, capped at today, and sent as
  `transaction_date`.
- Errors now display inside the open dialog form; opening or cancelling the
  dialog clears the error.
- Associated form labels with their inputs and gave the form an accessible
  name.
- Quantity input now uses `min="0.01"` and `step="0.01"`.

## Files
- `frontend/src/utils/date.ts`
- `frontend/src/pages/InventoryPage.tsx`
- `frontend/src/pages/ConsumptionLogPage.tsx`
- `frontend/src/test/inventory.test.tsx`
- `docs/phases/phase-05-inventory-form.md`

## Tests
- Added three Inventory form tests: default local date sent, changed date sent,
  and rejected submission shown inside the form with the dialog still open.
- Before the fix all 3 failed (3 failed, 0 passed).
- Final: `npm run lint` exit 0 (existing warnings only), `npm test` 41 passed
  across 5 files, `npm run build` succeeded.
- Root: `ruff check .` passed; `pytest -q` with PostgreSQL test URL: 98 passed,
  0 skipped.

## Known Limitations
No date change is made to the API client types or backend validation; the
form's `max` constraint is client-side only.
