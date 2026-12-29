# Phase 12: Count Open Transfers in Risk, Scenarios, and Analytics

## Problem
Stockout risk ignored stock already moving to a facility, so a destination could show
as at risk while an approved or in-transit transfer was on its way. A source facility
also kept projecting stock it had reserved for an approved outgoing transfer.

## Change
- Added `TRANSFER_TRANSIT_DAYS = 2` and the shared
  `get_transfer_schedules()` function in `app/services/risk.py`.
  - Incoming transfers are `APPROVED` or `IN_TRANSIT` transfers whose destination is
    the facility. `APPROVED` arrives `today + 2`. `IN_TRANSIT` arrives
    `max(dispatch_date + 2, today + 1)`.
  - Arrival dates before the first forecast point are clamped to that point; arrivals
    after the last forecast point are ignored.
  - Reserved outgoing transfers are `APPROVED` transfers whose source is the
    facility and are deducted on the first forecast point. `IN_TRANSIT` outgoing
    stock has already left the physical balance and is not subtracted again.
  - `COMPLETED`, `CANCELLED`, and recommendations without a transfer are not
    counted.
- Extended `calculate_risk()` with separate `transfer_in_schedule` and
  `outgoing_schedule` arguments. `incoming_stock_quantity` remains purchase orders
  only; `transfer_in_quantity` and `transfer_out_quantity` are calculated
  separately. Physical `inventory_on_hand` and `currently_out_of_stock` remain
  unchanged.
- `generate_risk_assessment()` uses the shared transfer schedules, stores both
  transfer quantities, and sets `CALCULATION_VERSION` to `"1.2"`.
- Added nullable `risk_assessments.transfer_in_quantity` and
  `risk_assessments.transfer_out_quantity` with Alembic revision
  `20261228_open_transfers` (`down_revision = "20261228_stockout_demand"`).
- Exposed both fields from the risk API response and risk explanation. The
  explanation includes transfers in `projected_inventory`, treating legacy null
  values as zero while returning null fields for old assessments.
- Scenario snapshots now store `transfers: {incoming, outgoing}` from the shared
  schedule function. New scenarios use `scenario-1.2`; `scenario-1.1` snapshots
  replay with identical legacy result keys and values. Purchase-order delays affect
  purchase orders only and leave transfer schedules unchanged. New scenario results
  include the transfer quantities, their differences, and an explanation line.
- Analytics positions use the updated scenario snapshots/positions, so open
  transfers are counted once. Redistribution was not changed; it still uses its
  existing open commitment handling and does not pass transfer schedules to
  `calculate_risk()`.
- Updated frontend types and the Risk page table and explanation modal to show
  `Incoming by transfer: N` and `Reserved for transfer: N` only when the value is
  above zero.

## Files
- `app/services/risk.py`
- `app/models/core.py`
- `app/schemas/risk.py`
- `app/api/routes/decision_support.py`
- `app/services/experiments.py`
- `alembic/versions/20261228_open_transfers.py`
- `frontend/src/types/api.ts`
- `frontend/src/pages/StockoutRiskPage.tsx`
- `tests/test_open_transfers.py`
- `tests/test_open_transfer_scenarios.py`
- `tests/test_open_transfer_api.py`
- `tests/test_lead_time.py` (only the two approved `"1.1"` version assertions on
  lines 174–175 changed to `"1.2"`)
- `frontend/src/test/open-transfers.test.tsx`
- `docs/phases/phase-12-open-transfers.md`

## Tests
Added backend tests for:
- approved/in-transit/completed/cancelled transfers for both destination and source
- overdue in-transit arrivals and clamping to the first forecast point
- arrivals beyond the forecast horizon, and no-transfer unchanged behaviour
- incoming transfers delaying/removing a breach and outgoing reservations bringing
  a breach earlier while physical stock stays unchanged
- in-transit source stock not being double-subtracted
- redistribution output remaining unchanged with an open transfer
- legacy `scenario-1.1` replay, new `scenario-1.2` transfer snapshots and
  purchase-order-only delay adjustment, and analytics position snapshots
- risk API, list API, legacy null fields, explanation fields, and projected
  inventory

Added frontend tests for transfer text appearing above zero and staying hidden at
zero/null on the Risk page table and explanation modal.

Failing first before implementation:
- Backend targeted run stopped during collection with
  `ImportError: cannot import name 'TRANSFER_TRANSIT_DAYS' from 'app.services.risk'`.
- Frontend: `src/test/open-transfers.test.tsx` had 2 failed / 2 total
  (`Unable to find an element with the text: Incoming by transfer: 40` in the table
  and explanation tests).
- No existing tests were edited except the approved two `"1.1"` → `"1.2"`
  assertions in `tests/test_lead_time.py` lines 174–175.

## Verification
- `MEDSTOCK_POSTGRES_TEST_URL=... pytest -q`: 171 passed, 1 warning
- `pytest -q` without PostgreSQL test URL: 167 passed, 4 skipped, 1 warning
- `ruff check .`: passed
- `npm --prefix frontend run lint`: passed (existing warnings only)
- `npm --prefix frontend test`: 11 files, 57 tests passed
- `npm --prefix frontend run build`: passed
- PostgreSQL migration on a disposable `phase11_phase12_open_transfers` database:
  upgrade to head created nullable numeric `risk_assessments.transfer_in_quantity`
  and `transfer_out_quantity`; downgrade to `20261228_stockout_demand` removed both;
  re-upgrade to head, downgrade to base, and re-upgrade to head all succeeded.

## Known Limitations
- Transit time is assumed to be 2 days for every transfer rather than measured.
- Late transfers (including overdue in-transit transfers) are treated
  optimistically as arriving on the earliest allowed day (`today + 1` for
  in-transit, `today + 2` for approved).
- Saved risk assessments are snapshots and must be regenerated after a transfer is
  created, dispatched, cancelled, or completed to reflect the changed position.
- Scenario replay uses the transfer schedule saved in the snapshot; it does not
  read later transfer changes.
