# Phase 18: Alerts

## Problem
Operational conditions were visible only by opening separate risk, batch, and
ordering screens. There was no unified alert record, no way to acknowledge an
alert, no database guarantee that a subject had only one unresolved alert, no
open-alert count for dashboards or navigation, and no single API for listing
and filtering stockout-risk, expiry, and overdue-order conditions.

## Change
### Backend
- Added `Alert` persistence in `app/models/core.py` with:
  - `AlertType` (`STOCKOUT_RISK`, `EXPIRY`, `ORDER_OVERDUE`), `AlertSeverity`
    (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`), and `AlertStatus` (`OPEN`,
    `ACKNOWLEDGED`, `RESOLVED`).
  - Facility, optional medicine/batch/purchase-order links, `subject_key`,
    JSON `reasons`, acknowledgement user/time, resolution time, and created/
    updated timestamps.
  - `UTCDateTime` so UTC-aware timestamps round-trip consistently on SQLite.
  - Partial unique index `uq_alerts_unresolved_subject` on
    `(alert_type, subject_key)` where `status <> 'RESOLVED'`, guaranteeing at
    most one unresolved alert per subject.
- Added Alembic revision `20270103_alerts`
  (`down_revision = "20270102_batches"`) creating the `alerts` table, indexes,
  and the partial unique index. There is no backfill. Downgrade drops the
  index and table cleanly.
- Added alert synchronization and lifecycle rules in
  `app/services/alerts.py`:
  - `STOCKOUT_RISK` is derived from the latest saved risk assessment for a
    facility/medicine pair. One alert lists all applicable reasons:
    `RISK_LEVEL_CRITICAL`, `RISK_LEVEL_HIGH`, `ORDER_TOO_LATE`, and
    `ORDER_BY_WITHIN_3_DAYS`. The within-3-days reason is not added when the
    order-by date is already past.
  - `EXPIRY` considers batches with `quantity > 0`. Expired batches are `HIGH`
    (`BATCH_EXPIRED`); batches expiring today through 30 days ahead are
    `MEDIUM` (`BATCH_EXPIRING_SOON`).
  - `ORDER_OVERDUE` considers `CONFIRMED` and `PARTIALLY_RECEIVED` purchase
    orders whose expected delivery date is before today, and is always `HIGH`
    (`ORDER_PAST_EXPECTED_DATE`). The alert carries the medicine of the ordered
    item so the Alerts page displays it and the `medicine_id` list filter finds
    it.
  - Existing unresolved alerts are updated in place when reasons or severity
    change, and left alone when unchanged. A severity increase reopens an
    `ACKNOWLEDGED` alert to `OPEN` and clears acknowledgement. A cleared
    condition auto-resolves the alert.
  - `sync_risk_alert` flushes only. `generate_risk_assessment` calls it inside
    a savepoint and logs failures, so alert synchronization can never fail a
    risk-assessment save.
  - `sync_date_alerts` is idempotent, syncs on alerts list/open-count/
    acknowledge-all requests and on dashboard requests, uses savepoint
    recovery for concurrent inserts, and auto-resolves only stale `EXPIRY` and
    `ORDER_OVERDUE` alerts. An open purchase order does not resolve a
    `STOCKOUT_RISK` alert.
- Added alert API endpoints in `app/api/routes/alerts.py` and schemas in
  `app/schemas/alerts.py`:
  - `GET /api/v1/alerts` with `type`, `severity`, `status`, `facility_id`,
    `medicine_id`, `page`, and `page_size` filters. Results sort by severity
    (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`) and then newest first.
  - `GET /api/v1/alerts/open-count` counting only `OPEN` alerts, optionally
    scoped to a facility. Acknowledging lowers the count immediately, and an
    alert reopened by severity escalation counts again.
  - `POST /api/v1/alerts/{alert_id}/acknowledge` moving `OPEN` to
    `ACKNOWLEDGED` with user/time and an `ALERT_ACKNOWLEDGED` audit event.
    Repeated acknowledgement is idempotent with no extra audit; resolved alerts
    return HTTP 409.
  - `POST /api/v1/alerts/acknowledge-all` applying the same matching filters.
    Inventory Officers are scoped to their assigned facility on list, count,
    and acknowledge-all, and single-alert acknowledgement of another facility
    returns HTTP 403.
  - All roles may read and acknowledge alerts.
- Added `open_alerts_count` to the dashboard read model and summary schema,
  using the same `OPEN`-only count as the open-count endpoint and sidebar badge.

### Frontend
- Added alert types and API client methods (`getAlerts`, `getOpenAlertCount`,
  `acknowledgeAlert`, `acknowledgeAllAlerts`) in `frontend/src/types/api.ts`
  and `frontend/src/api/client.ts`.
- Added `AlertsPage` with type, severity, status, and facility filters,
  pagination, reasons, status/severity badges, single and bulk acknowledgement,
  and related-page links to Stockout Risk, Batches, and Orders. Inventory
  Officers see only their own facility.
- Added an Alerts item with an open-count badge to the sidebar, refreshed on
  mount and immediately after alert actions via the `alerts-updated` window
  event, so acknowledgement lowers the badge without a page reload.
- Added an Open alerts card to the dashboard that navigates to the Alerts page,
  and wired the page into `App.tsx`.

### Approved corrections to new Phase 18 tests
Three tests created in this phase were corrected after approval; no pre-existing
tests were edited and alert behavior was not changed to fit a test:
- The acknowledge-all test resets all alerts to `OPEN` before the officer call
  while keeping the assertion that facility B remains unchanged.
- The refresh-all test adds 90 days of consumption history for facility A so
  both pairs succeed, keeping `failed == 0`.
- The list/sorting test keeps expired batches as `HIGH`, adjusts the expected
  order and counts, and accounts for date sync recreating an `OPEN` alert for a
  still-active condition after manually resolving it.

### Phase 18 fix: open-only counts and overdue-order medicine
- Open count (`count_open_alerts`, `/api/v1/alerts/open-count`, dashboard
  `open_alerts_count`, and the sidebar badge) now counts only `OPEN` alerts.
  Acknowledged alerts no longer count, while an alert reopened by severity
  escalation counts again. The sidebar badge refreshes immediately after
  acknowledgement through the existing `alerts-updated` event.
- `ORDER_OVERDUE` alerts now set `medicine_id` from the purchase order's ordered
  item. The Alerts page shows that medicine name and the list API
  `medicine_id` filter finds the alert. For a multi-item order the
  deterministic first item by ID is used.
- Updated the approved new test `test_open_count_counts_acknowledged_alerts_until_resolved`
  to `test_open_count_counts_only_open_alerts`, asserting the count is zero
  after acknowledgement for both open-count and dashboard responses.
- Added backend tests for reopened-escalation counting and overdue-order
  medicine/filter behavior, and a frontend test for immediate sidebar badge
  lowering after acknowledgement.

## Files
- `app/models/core.py`
- `app/services/alerts.py` (new)
- `app/services/risk.py`
- `app/services/dashboard.py`
- `app/schemas/alerts.py` (new)
- `app/schemas/dashboard.py`
- `app/api/routes/alerts.py` (new)
- `app/main.py`
- `alembic/versions/20270103_alerts.py` (new)
- `tests/test_alerts.py` (new)
- `tests/test_alerts_postgres.py` (new)
- `frontend/src/types/api.ts`
- `frontend/src/api/client.ts`
- `frontend/src/pages/AlertsPage.tsx` (new)
- `frontend/src/components/layout/Sidebar.tsx`
- `frontend/src/pages/DashboardPage.tsx`
- `frontend/src/App.tsx`
- `frontend/src/test/alerts.test.tsx` (new)
- `docs/phases/phase-18-alerts.md` (this file)

## Tests
New backend tests in `tests/test_alerts.py` cover:
- `STOCKOUT_RISK` creation from CRITICAL/HIGH assessments and order-by timing
  for MEDIUM/LOW assessments, with combined reasons in one alert
- `EXPIRY` severity for expired and expiring-within-30-days batches, ignoring
  zero-quantity batches
- `ORDER_OVERDUE` for confirmed and partially received orders past expected
  date, ignoring draft/received/cancelled and not-yet-due orders, carrying the
  ordered medicine and matching the `medicine_id` filter
- Risk sync on single risk generation and refresh-all, including never failing
  the assessment save when alert sync raises
- Date sync idempotency and database rejection of duplicate unresolved alerts
- Auto-resolution and recreation when conditions clear and recur, including an
  open purchase order not resolving a risk alert
- Acknowledgement, idempotency, audit records, resolved-alert 409, bulk
  acknowledgement with filters, and Inventory Officer facility scoping
- List filters, pagination, severity-then-newest sorting, and open-count
  behavior
- Open count counting only `OPEN` alerts, excluding acknowledged alerts, and
  including an alert reopened by severity escalation, for both open-count and
  dashboard responses
- Migration upgrade/downgrade on SQLite and no backfill
- Dashboard open-alert count

`tests/test_alerts_postgres.py` covers two concurrent date syncs on PostgreSQL
creating no duplicate alerts.

New frontend tests in `frontend/src/test/alerts.test.tsx` cover:
- Alert reasons, statuses, related links, ordered medicine display, and filter
  request parameters
- Single and bulk acknowledgement
- Inventory Officer facility scoping
- Sidebar Alerts navigation and open-count badge, including immediate lowering
  after acknowledgement without a page reload
- Dashboard open-alert count card and navigation

Failing-first before implementation:
```text
==================================== ERRORS ====================================
ImportError while importing test module 'tests/test_alerts.py'
...
E   ImportError: cannot import name 'Alert' from 'app.models.core'
```

```text
FAIL  src/test/alerts.test.tsx [ src/test/alerts.test.tsx ]
Error: Failed to resolve import "../pages/AlertsPage" from "src/test/alerts.test.tsx".
Does the file exist?
```

Failing-first for the Phase 18 fix:
```text
FAILED tests/test_alerts.py::test_order_overdue_alert_carries_ordered_medicine_and_medicine_filter
    assert row["medicine_id"] == str(env["medicine_b"].id)
E   AssertionError: assert None == '<medicine-b-uuid>'

FAILED tests/test_alerts.py::test_open_count_counts_only_open_alerts
    assert count.json()["count"] == 0
E   assert 1 == 0

FAILED tests/test_alerts.py::test_open_count_counts_alert_reopened_by_severity_escalation
    assert client.get("/api/v1/alerts/open-count", ...).json()["count"] == 0
E   assert 1 == 0

3 failed, 16 deselected
```

The new frontend immediate-badge test passed before the fix because the
`alerts-updated` refresh wiring already existed; the backend count rule was the
defect it exercises.

Test counts after implementation:
- New Phase 18 backend tests: **19 passed** in `tests/test_alerts.py` and
  **1 passed** in `tests/test_alerts_postgres.py` (**20 new tests**).
- Full backend suite with `MEDSTOCK_POSTGRES_TEST_URL`: **272 passed**
  (252 before this phase).
- New frontend tests: **6 passed** in `src/test/alerts.test.tsx`.
- Full frontend suite: **96 passed** across 17 files (90 across 16 before this
  phase).

## Verification Results
- `MEDSTOCK_POSTGRES_TEST_URL` pointed at disposable local
  `phase11_alerts_fix`: `uv run --env-file .env pytest -q`: **272 passed**
  (1 existing Starlette/httpx deprecation warning).
- `uv run ruff check .`: **All checks passed!**
- PostgreSQL migration on disposable `phase11_alerts_migration`:
  - `alembic upgrade head` reached `20270103_alerts`.
  - `alembic downgrade 20270102_batches` removed the alert objects.
  - `alembic upgrade head` re-applied cleanly; `alembic current` reported
    `20270103_alerts (head)`.
- SQLite migration upgrade/downgrade is covered in the backend suite.
- `npm --prefix frontend run lint`: passed (existing warnings plus the new
  `AlertsPage` set-state-in-effect warning).
- `npm --prefix frontend test`: **96 passed** across 17 files.
- `npm --prefix frontend run build`: passed (existing large-chunk warning).

### Alert severity assignment
| Alert type | Condition | Severity | Reason code(s) |
| --- | --- | --- | --- |
| `STOCKOUT_RISK` | Latest risk level `CRITICAL` | `CRITICAL` | `RISK_LEVEL_CRITICAL`, plus order-by reason if triggered |
| `STOCKOUT_RISK` | Latest risk level `HIGH` | `HIGH` | `RISK_LEVEL_HIGH`, plus order-by reason if triggered |
| `STOCKOUT_RISK` | Latest risk level `MEDIUM`/`LOW` and `order_by_date < today` | `MEDIUM` | `ORDER_TOO_LATE` |
| `STOCKOUT_RISK` | Latest risk level `MEDIUM`/`LOW` and order-by date today through 3 days ahead | `MEDIUM` | `ORDER_BY_WITHIN_3_DAYS` |
| `STOCKOUT_RISK` | Latest risk level `MEDIUM`/`LOW` with no order-by trigger | No alert | — |
| `EXPIRY` | Batch `quantity > 0` and `expiry_date < today` | `HIGH` | `BATCH_EXPIRED` |
| `EXPIRY` | Batch `quantity > 0` and expiry today through 30 days ahead | `MEDIUM` | `BATCH_EXPIRING_SOON` |
| `ORDER_OVERDUE` | Open purchase order past expected delivery date | `HIGH` | `ORDER_PAST_EXPECTED_DATE` |

### Seeded disposable database refresh counts
On fresh disposable `phase11_alerts_demo`: migrations to head, `scripts/seed.py
--as-of 2027-01-02`, then one 7-day moving-average refresh with 14-day horizon
over all eligible pairs:

```text
status=completed total=248 succeeded=248 failed=0
```

After date-alert synchronization, open alert counts by type and severity:

| Alert type | CRITICAL | HIGH | MEDIUM | LOW | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| `STOCKOUT_RISK` | 27 | 11 | 9 | 0 | 47 |
| `EXPIRY` | 0 | 0 | 0 | 0 | 0 |
| `ORDER_OVERDUE` | 0 | 0 | 0 | 0 | 0 |
| **Total** | **27** | **11** | **9** | **0** | **47** |

All 47 alerts were `OPEN`. The seeded batch expires in 540 days and the seeded
purchase order is due in 10 days, so no expiry or overdue-order alerts existed
for that as-of date.

## Known Limitations
- Date alerts have no scheduler; they synchronize when alerts list/open-count/
  acknowledge-all or dashboard endpoints are requested.
- An order-by date that comes within 3 days only raises an alert after a new
  risk assessment. `STOCKOUT_RISK` order-by timing is evaluated when a risk
  assessment is saved; a date crossing the order-by threshold without a new
  assessment does not create or update the alert until the next risk
  generation/refresh.
- There is no manual resolve endpoint, alert assignment, mute/snooze, or
  notification delivery. Alerts resolve automatically only when their
  condition clears.
- Only `OPEN` alerts count in the sidebar badge, open-count endpoint, and
  dashboard card. Acknowledged alerts remain visible in the alerts list but do
  not count unless a severity escalation reopens them.
- For multi-item purchase orders, the order-level `ORDER_OVERDUE` alert carries
  the deterministic first ordered item's medicine because the alert model has
  a single `medicine_id`.
- The migration does not backfill alerts for conditions that existed before
  this phase; alerts are created on subsequent sync/risk saves.
- Frontend updates are request-driven rather than real-time; the sidebar badge
  refreshes on mount and immediately after alert actions through the
  `alerts-updated` event.
