# Phase 10: Use Lead Time in Stockout Risk

## Problem
`FacilityMedicinePolicy.lead_time_days` was stored but never used by stockout risk
assessments, so the system could not tell users whether it was already too late
to place an order.

## Change
- Added nullable `risk_assessments.lead_time_days` and a new Alembic revision
  `20261228_lead_time` (down revision `20261102_settings`).
- Added read-only `RiskAssessment.order_by_date` and
  `RiskAssessment.order_too_late` properties that centralise the rule:
  - `order_by_date = projected_breach_date - lead_time_days`
  - `lead_time_days` null: `order_too_late` null
  - `order_by_date` null (no projected breach): `order_too_late` false
  - otherwise: `order_too_late = order_by_date < date.today()`
    (`order_by_date == today` is not too late)
- `generate_risk_assessment` snapshots `policy.lead_time_days`; calculation
  version is now `1.1`. Risk levels, thresholds, shortage maths and
  redistribution are unchanged.
- Exposed `lead_time_days`, `order_by_date` and `order_too_late` from
  `RiskAssessmentResponse`, the risk explanation endpoint and
  `DashboardRiskItem`.
- Dashboard summary now includes `order_too_late_count` over the latest
  assessment per pair with the existing filters and officer scoping. The
  worklist sorts by risk level, then too-late first, then the existing keys.
- Frontend types and pages display "Too late to order" (red badge) when true,
  otherwise "Order by <date>" (amber badge) when a date exists, otherwise
  nothing extra, on the StockoutRiskPage table and explanation modal and the
  DashboardPage worklist. The dashboard summary card shows the too-late count.

## Files
- `alembic/versions/20261228_lead_time.py`
- `app/models/core.py`
- `app/services/risk.py`
- `app/schemas/risk.py`
- `app/api/routes/decision_support.py`
- `app/schemas/dashboard.py`
- `app/services/dashboard.py`
- `frontend/src/types/api.ts`
- `frontend/src/pages/StockoutRiskPage.tsx`
- `frontend/src/pages/DashboardPage.tsx`
- `tests/test_lead_time.py`
- `frontend/src/test/lead-time.test.tsx`

## Tests
Added backend tests for:
- order-by date in the past, today and the future; no breach; lead time zero;
  pre-existing row with null lead time
- assessment saved two days ago with `days_to_breach == lead_time_days` is too
  late; `order_by_date == today` is not too late
- snapshot unchanged after the policy lead time is edited
- API, explanation and dashboard fields, dashboard count and worklist order
- officer dashboard count and worklist scoped to their own facility

Added frontend tests for the three display states in the StockoutRiskPage table
and explanation modal and the DashboardPage worklist, plus the dashboard count.

Failing first before implementation:
- Initial implementation: backend 7 failed and 3 fixture errors, frontend
  3 failed (missing column, properties, fields and display states).
- Passed-order-by fix: backend 2 failed, 10 passed (`test_order_timing_properties`
  for a past order-by date and `test_passed_order_by_date_is_too_late_even_when_days_match_lead_time`).
No existing tests were edited.

## Verification
- `pytest -q` with `MEDSTOCK_POSTGRES_TEST_URL`: 138 passed, 1 warning
- `ruff check .`: passed
- `npm --prefix frontend run lint`: passed (existing warnings only)
- `npm --prefix frontend test`: 9 files, 53 tests passed
- `npm --prefix frontend run build`: passed
- PostgreSQL migration on a disposable database: `upgrade 20261228_lead_time`
  created nullable integer `risk_assessments.lead_time_days`;
  `downgrade 20261102_settings` removed it; re-upgrade to head and downgrade
  to base both succeeded.

## Known Limitations
- A forecast shorter than the lead time cannot see all late breaches because
  breach detection is limited to the forecast horizon.
- Redistribution does not use lead time.
- Past supplier delays are not modelled.
- Assessments saved before this phase have a null lead time snapshot and expose
  null order timing fields until regenerated.
