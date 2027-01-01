# Phase 16a: Ordering and Receiving (Backend Only)

## Problem
The prototype stored `purchase_orders` and `purchase_order_items` rows (for
example a seed demonstration order) but had no backend workflow to calculate a
suggested order quantity, create a confirmed purchase order, change its expected
date, receive stock against it, cancel it, close a partial delivery short, or
measure supplier delivery performance. Receiving also had to update inventory
through the authoritative ledger atomically, prevent duplicate stock from a
retried client request key or concurrent receipt, and preserve permission
scoping for Inventory Officers.

## Change
- Added `app/services/ordering.py` with:
  - `REVIEW_PERIOD_DAYS = 14`, `planning_horizon = lead_time_days + 14`, and
    `suggest_order_quantity`. The suggestion uses the latest completed forecast
    that passes the existing freshness rule (`usable_forecast_points`); when
    fewer than `P` daily points are available it uses the forecast's average
    daily demand × `P`. It includes forecast demand, safety stock, inventory on
    hand, open purchase-order remaining quantity, open incoming transfers, and
    approved outgoing reserved transfers, rounds up to whole units, floors at
    zero, and returns every component. Missing/stale forecasts return a clear
    HTTP 422 error.
  - `create_purchase_order`: `CONFIRMED` status, one medicine item, positive
    quantity, active facility/medicine, unique reference (generated if omitted),
    `order_date = today`, and expected date today or later defaulting to
    today + policy lead time.
  - `change_expected_delivery_date`: only on open (`CONFIRMED` or
    `PARTIALLY_RECEIVED`) orders.
  - `receive_purchase_order`: locks the purchase order row, checks the unique
    client request key for idempotency, validates positive quantity no greater
    than remaining, date not future and not before the order date, then in one
    transaction writes a `RECEIPT` through
    `record_inventory_transaction(..., commit=False)`, inserts a
    `purchase_order_receipts` row, updates `quantity_received`, and sets status
    to `PARTIALLY_RECEIVED` or `RECEIVED`. Exceptions roll back the whole
    transaction.
  - `cancel_purchase_order`: only while nothing has been received.
  - `close_short_purchase_order`: only from `PARTIALLY_RECEIVED`; sets status
    `RECEIVED` and `closed_at` while leaving ordered and received quantities
    unchanged.
  - `get_supplier_performance`: per supplier over `RECEIVED` orders, returns
    fill rate (`received / ordered`), mean days from order date to final
    receipt, and share of measurable orders completed by the expected date;
    metrics are `"n/a"` when no closed data exists.
  - Audit actions `PURCHASE_ORDER_CREATED`,
    `PURCHASE_ORDER_EXPECTED_DATE_CHANGED`, `PURCHASE_ORDER_RECEIVED`,
    `PURCHASE_ORDER_CANCELLED`, and `PURCHASE_ORDER_CLOSED_SHORT` on entity type
    `purchase_order`.
- Added optional `commit: bool = True` to `record_inventory_transaction` so the
  purchase-order receive workflow can commit the ledger movement, balance
  update, receipt, order status, and audit event together; existing callers are
  unchanged.
- Added `PurchaseOrderReceipt` model and nullable `PurchaseOrder.order_date` /
  `PurchaseOrder.closed_at`, plus `overdue` and `remaining_quantity` properties.
- Added Alembic revision `20270101_order_receiving`
  (`down_revision = "20261231_refresh_jobs"`) adding the two nullable columns to
  `purchase_orders` and creating `purchase_order_receipts` with foreign keys,
  `quantity > 0` check constraint, and unique `client_request_key`. The revision
  upgrades, downgrades to `20261231_refresh_jobs`, and upgrades again cleanly on
  PostgreSQL.
- Added `app/schemas/ordering.py` and `app/api/routes/purchase_orders.py`,
  mounted at `/api/v1/purchase-orders`:
  - `GET /suggestion` (all authenticated roles; officers scoped to own facility)
  - `POST ""` create (Admin/Manager)
  - `GET ""` list with facility/medicine/status/supplier/overdue filters and
    pagination (officers scoped)
  - `GET /supplier-performance` (officers scoped)
  - `GET /{id}` detail with items and receipts (officers scoped)
  - `POST /{id}/expected-date`, `POST /{id}/cancel`,
    `POST /{id}/close-short` (Admin/Manager)
  - `POST /{id}/receive` (Admin/Manager or Officer assigned to the order's
    facility)
- Existing risk, redistribution, and forecast calculations were not changed;
  the existing risk query already uses ordered − received quantity, so a
  partial receipt is counted in inventory on hand while only the remaining
  quantity is counted as incoming.

## Files
- `app/models/core.py`
- `app/services/inventory.py`
- `app/services/ordering.py` (new)
- `app/schemas/ordering.py` (new)
- `app/api/routes/purchase_orders.py` (new)
- `app/main.py`
- `alembic/versions/20270101_order_receiving.py` (new)
- `tests/test_ordering.py` (new)
- `tests/test_ordering_postgres.py` (new)
- `docs/phases/phase-16-ordering.md` (this file)

No existing tests were edited and no frontend files were changed.

## Tests
New backend tests cover:
- hand-calculated suggested quantity with short forecast, open order remaining,
  incoming transfer, and reserved outgoing transfer components
- rounding up to whole units and zero floor
- missing and stale forecast error responses
- create defaults (reference, expected date, `order_date`, `CONFIRMED`) and
  validation errors, duplicate reference rejection, and create audit
- expected-date change on open/partially received orders, past date rejection,
  closed-order rejection, and audit
- partial and full receipt creating ledger `RECEIPT`, receipt rows, inventory
  balance increase, status transitions, and audits
- invalid receipt quantity/date validation and no partial writes
- cancel restrictions (nothing received only) and close-short restrictions
  preserving ordered quantity
- Admin/Manager/Officer permissions, officer receive facility check, officer
  list/detail/suggestion read scoping, and anonymous rejection
- atomic rollback of ledger transaction, balance, receipt, quantity, and status
  when a failure occurs after the inventory service write
- repeated client request key idempotency (no duplicate stock/receipt/audit) and
  cross-order key conflict
- list filters/pagination and overdue flag for open vs closed/cancelled orders
- supplier performance fill rate, mean days to final receipt, on-time share,
  and `"n/a"` for a supplier with no closed orders
- risk seeing received stock in inventory on hand and only the remaining
  purchase-order quantity as incoming (not the received part twice)
- two concurrent PostgreSQL receipts with the same client request key recording
  stock once, and two concurrent receipts with different keys preventing
  over-receipt through the order row lock

Failing-first before implementation:
```text
ImportError while importing test module '/var/www/html/medstock-insight/tests/test_ordering.py'.
tests/test_ordering.py:17: in <module>
    from app.models.core import (
E   ImportError: cannot import name 'PurchaseOrderReceipt' from 'app.models.core'
ERROR collecting tests/test_ordering.py
ERROR collecting tests/test_ordering_postgres.py
ERROR tests/test_ordering.py
ERROR tests/test_ordering_postgres.py
!!!!!!!!!!!!!!!!!!! Interrupted: 2 errors during collection !!!!!!!!!!!!!!!!!!!!
```

Test counts after implementation:
- Backend new Phase 16a tests: **26 passed** in `tests/test_ordering.py` and
  **2 passed** in `tests/test_ordering_postgres.py` (**28 new tests**).
- Full backend suite with `MEDSTOCK_POSTGRES_TEST_URL`:
  **231 passed** (up from 203 before this phase).

## Verification Results
- `uv run --env-file .env pytest -q` with
  `MEDSTOCK_POSTGRES_TEST_URL` pointing at disposable
  `phase11_ordering_test_20270101`: **231 passed**.
- `uv run ruff check .`: **All checks passed!**
- PostgreSQL migration on disposable
  `phase16_ordering_migration_20270101b`:
  - `alembic upgrade head` created nullable `order_date` and `closed_at` on
    `purchase_orders` and `purchase_order_receipts` with the unique client key,
    positive quantity check constraint, and foreign keys.
  - `alembic downgrade 20261231_refresh_jobs` removed the table and both columns.
  - `alembic upgrade head` recreated them and current revision is
    `20270101_order_receiving (head)`.
- Frontend unchanged but phase checks run:
  - `npm --prefix frontend run lint`: passed (pre-existing warnings only).
  - `npm --prefix frontend test`: **61 passed** across 12 files.
  - `npm --prefix frontend run build`: passed.

## Known Limitations
- New purchase orders intentionally support one medicine each; the receive
  payload accepts an optional `item_id` for legacy multi-item orders, and
  requires it when an order has more than one item.
- Suggested quantities are computed on demand from current policy, forecast,
  inventory, and open commitments; they are not persisted as a snapshot and no
  order is created automatically. Pending redistribution recommendations are not
  included in reserved transfers (matching the existing risk commitment rule).
- Supplier performance is display-only and aggregates overall/optionally by
  facility; it has no effect on risk, redistribution, or forecast results. Legacy
  orders without `order_date` fall back to `created_at` date for day counts, and
  orders without receipt rows or without closed orders report `"n/a"` where
  data is unavailable.
- No frontend ordering/receiving screens were added in this backend-only phase.
