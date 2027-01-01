# Phase 17: Batches and Expiry

## Phase 17a: Backend

## Problem
The prototype had a `batches` table used only by optional single-batch transfer
checks. Ordinary receipts, consumption, adjustments, purchase-order receiving,
and multi-batch transfers did not maintain batch quantities, expired stock could
still count as usable inventory in planning, and there was no movement history
linking batch changes to the authoritative inventory ledger or general API for
viewing batches. Operators also needed a safe way to write off expired stock
and a clear record of how FEFO consumption and transfers moved batches.

## Change
- Added batch domain rules in `app/services/batches.py`:
  - A batch is expired when `expiry_date < today`; stock with no batch row is
    valid unbatched stock; total batch quantity never exceeds the inventory
    balance.
  - `usable_stock = max(balance - expired batch quantity, 0)` and
    `expired_batch_quantity` queries that expired portion.
  - `receive_into_batch` validates that `batch_number` and `expiry_date` are
    both present, rejects expiry dates before today, merges a receipt into an
    existing batch with the same number and expiry, and rejects the same number
    with a different expiry.
  - `split_fefo` allocates decrements across unexpired batches earliest-expiry
    first and leaves any remainder as unbatched consumption; expired batches
    are never consumed.
  - `list_batches` filters by facility, medicine, expired state, and expiring
    window (inclusive of today through today + N days).
- Added `BatchMovement` (`batch_movements`) with signed `quantity` linked to
  `inventory_transactions` and `batches`, a nonzero quantity check constraint,
  and indexes on both foreign keys. Every batch quantity change writes a
  movement; unbatched stock intentionally has no batch movement.
- Extended `Batch` with the `expired` property and `RiskAssessment` with
  `expired_quantity`.
- Updated `app/services/inventory.py`:
  - Manual `RECEIPT` accepts optional `batch_number` + `expiry_date`, rejects
    partial pairs and past expiry dates, accumulates same-number/same-expiry
    batches, and rejects conflicting expiry dates.
  - `CONSUMPTION`, `ADJUSTMENT_OUT` without `batch_id`, and direct decreasing
    flows consume unexpired batches FEFO then unbatched stock; expired stock is
    never consumed and operations exceeding usable stock return HTTP 409.
  - `ADJUSTMENT_OUT` with `batch_id` is a write-off that reduces that specific
    batch, expired or valid, and records a negative movement.
  - Ledger transaction, balance change, batch change, and batch movements all
    commit or roll back together; failures during a direct transaction roll back
    all pending writes.
- Updated purchase-order receiving (`app/services/ordering.py` and
  `app/schemas/ordering.py`) so receipts accept optional `batch_number` and
  `expiry_date` with the same both-or-neither validation, expired-date
  rejection, same-batch merge, idempotent `client_request_key` retry behavior,
  and atomic rollback of balance, batch, ledger, movement, receipt, and order
  status on failure.
- Updated `app/services/transfer.py`:
  - Transfer creation and dispatch check usable source stock, reject expired
    chosen batches, and consume multi-batches FEFO then unbatched stock when no
    `batch_id` is chosen. A chosen `batch_id` still moves only that batch.
  - Dispatch records negative batch movements on the `TRANSFER_OUT` ledger
    transaction; completion resolves those movements, preserves batch numbers
    and expiry dates at the destination (merging same-number/same-expiry
    batches), records positive destination movements on `TRANSFER_IN`, and
    rejects a destination number with a different expiry with HTTP 409 before
    mutating destination balance, batches, ledger, movements, or transfer
    status. Legacy transfers without movement rows fall back to their stored
    `batch_id`.
- Updated planning calculations to use usable stock:
  - Risk assessment calculates projected stock, breach, and stockout from
    balance minus expired batch quantity, while storing total
    `inventory_on_hand` plus separate `expired_quantity`.
  - Redistribution positions, surplus/shortage candidates, recommendation
    generation, and approval revalidation use usable stock.
  - Order suggestions use usable stock as on-hand inventory.
  - Scenario capture stores usable stock and new scenarios use
    `scenario-1.3`; `SUPPORTED_VERSIONS` keeps `scenario-1.1`,
    `scenario-1.2`, and `scenario-1.3`, and old saved scenario snapshots replay
    unchanged from their stored stock.
  - Risk `CALCULATION_VERSION` was bumped from `"1.2"` to `"1.3"`. Forecasting
    and backtesting were not changed.
- Added `GET /api/v1/batches` (`app/api/routes/batches.py`) returning batches
  filtered by `facility_id`, `medicine_id`, `expired`, and the expiring window
  (`expiring_within_days` with `within_days` / `days` aliases, default 90
  days), paginated with `expired` on each row. Inventory Officers are scoped to
  their assigned facility, with cross-facility requests rejected with HTTP 403.
- Added `expired_quantity` to the risk assessment response schema so risk APIs
  expose both total on-hand and expired quantity.
- Added Alembic revision `20270102_batches`
  (`down_revision = "20270101_order_receiving"`) creating `batch_movements`
  with foreign keys, check constraint, and indexes, adding
  `risk_assessments.expired_quantity` defaulting to `0.00`, and trimming
  historical over-allocated batches where batch totals exceed the balance by
  reducing earliest-expiring batches first. Downgrade removes only
  `batch_movements` and `expired_quantity`, leaving existing batch rows intact.
- Updated three existing assertions that pinned the previous calculation and
  scenario version strings (`tests/test_lead_time.py`,
  `tests/test_open_transfers.py`, `tests/test_open_transfer_scenarios.py`) to
  the required Phase 17a versions after approval.

## Files
- `app/models/core.py`
- `app/services/batches.py` (new)
- `app/services/inventory.py`
- `app/services/transfer.py`
- `app/services/risk.py`
- `app/services/redistribution.py`
- `app/services/ordering.py`
- `app/services/experiments.py`
- `app/schemas/batches.py` (new)
- `app/schemas/inventory.py`
- `app/schemas/ordering.py`
- `app/schemas/risk.py`
- `app/api/routes/batches.py` (new)
- `app/main.py`
- `alembic/versions/20270102_batches.py` (new)
- `tests/test_batches.py` (new)
- `tests/test_batches_postgres.py` (new)
- `tests/test_lead_time.py`
- `tests/test_open_transfers.py`
- `tests/test_open_transfer_scenarios.py`
- `docs/phases/phase-17-batches.md` (this file)

No frontend files were changed.

## Tests
New backend tests cover:
- FEFO consumption across earliest-expiring batches, unbatched remainder, and
  batch movements
- expired stock excluded from usable stock and blocked from consumption without
  partial writes
- write-off of expired and valid batches via `ADJUSTMENT_OUT` with `batch_id`,
  over-write-off rejection, and movements
- manual receipt batch validation, trimming, same-number accumulation, expiry
  conflict rejection, expired date rejection, and both-or-neither payload
  validation
- purchase-order receipt batch carry-through, idempotent retry, expired and
  conflicting batch handling, and atomic rollback
- multi-batch transfer preserving batch numbers and expiry dates at the
  destination, chosen `batch_id` transfer behavior, and destination expiry
  conflict rollback
- usable stock in risk assessment, order suggestion, redistribution candidates,
  recommendation generation and approval revalidation, and scenario capture
  with old `scenario-1.2` replay compatibility
- manual and purchase-order atomic rollback of balance, ledger transaction,
  batch, and movements on audit failure
- batch listing filters, expiring window aliases/default, expired flag, and
  Inventory Officer facility scoping
- risk API `expired_quantity` on generate and list responses
- SQLite migration trimming of over-allocated batches earliest-expiry-first and
  downgrade removing only new objects while preserving batch rows
- PostgreSQL concurrent consumption serializing on the balance/batch locks so
  only one of two competing consumptions succeeds and exactly one transaction
  and movement are recorded

Failing-first before implementation:
```text
==================================== ERRORS ====================================
__________________ ERROR collecting tests/test_batches.py ______________________
ImportError while importing test module '/var/www/html/medstock-insight/tests/test_batches.py'.
tests/test_batches.py:23: in <module>
    from app.models.core import (
E   ImportError: cannot import name 'BatchMovement' from 'app.models.core' (/var/www/html/medstock-insight/app/models/core.py)
_______________ ERROR collecting tests/test_batches_postgres.py ________________
ImportError while importing test module '/var/www/html/medstock-insight/tests/test_batches_postgres.py'.
tests/test_batches_postgres.py:17: in <module>
    from app.models.core import (
E   ImportError: cannot import name 'BatchMovement' from 'app.models.core' (/var/www/html/medstock-insight/app/models/core.py)
=========================== short test summary info ============================
ERROR tests/test_batches.py
ERROR tests/test_batches_postgres.py
!!!!!!!!!!!!!!!!!!! Interrupted: 2 errors during collection !!!!!!!!!!!!!!!!!!!!
```

Intermediate full-suite run after implementation showed the three expected
legacy version-string assertions failing (`tests/test_lead_time.py`,
`tests/test_open_transfers.py`, `tests/test_open_transfer_scenarios.py`) because
the required Phase 17a version bumps changed those values; those assertions were
updated after approval and the full suite passes.

Test counts after implementation:
- New Phase 17a tests: **15 passed** in `tests/test_batches.py` and
  **1 passed** in `tests/test_batches_postgres.py` (**16 new tests**).
- Full backend suite with `MEDSTOCK_POSTGRES_TEST_URL`: **247 passed**
  (up from 231 before this phase).

## Verification Results
- `MEDSTOCK_POSTGRES_TEST_URL` pointed at disposable local
  `phase11_batches17`: `uv run pytest -q`: **247 passed**.
- `uv run ruff check .`: **All checks passed!**
- PostgreSQL migration on disposable `phase11_batches_mig`:
  - Upgraded to `20270101_order_receiving`, inserted an over-allocated set
    (balance 50; batches 30/20/25).
  - `alembic upgrade head` created `batch_movements` and
    `risk_assessments.expired_quantity` and trimmed batches earliest-expiry-first
    to 5/20/25.
  - `alembic downgrade 20270101_order_receiving` removed `batch_movements` and
    `expired_quantity` while preserving batches 5/20/25.
  - `alembic upgrade head` re-applied cleanly at revision
    `20270102_batches (head)`.
- SQLite migration trimming/downgrade test passed within the backend suite.
- Frontend unchanged, but phase checks run:
  - `npm --prefix frontend run lint`: passed (existing warnings only).
  - `npm --prefix frontend test`: **78 passed** across 13 files.
  - `npm --prefix frontend run build`: passed.

## Known Limitations
- Expired stock is excluded from usable stock and warned about through the
  batch listing/expiring-window API, `expired` batch flags, and the risk
  assessment `expired_quantity`, but stock that will expire during a future
  forecast period is not deducted in advance from projected stock trajectories.
- The batch API is read-only in this backend-only phase; there is no batch CRUD
  UI or manual batch editing endpoint, and no frontend batches screen was added.
- Existing seeded batch rows and historical inventory transactions do not have
  backfilled `batch_movements`; movements are recorded for operations performed
  after this phase. Unbatched stock remains valid and has no batch movement row.
- Transfers dispatched before this phase have no multi-batch movement manifest;
  completion falls back to the stored single `batch_id` behavior.
- Batch consumption and receipt locking rely on the existing facility/balance
  row locks plus batch row locks; SQLite ignores row locks, so concurrency
  verification is provided by the PostgreSQL tests rather than SQLite.
