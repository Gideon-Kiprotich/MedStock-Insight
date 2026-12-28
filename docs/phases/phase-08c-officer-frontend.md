# Phase 08c: Officer Frontend Access

## Problem
Officers could see other facilities in selectors and pages/panels whose API
calls now return 403.

## Change
- Added `frontend/src/utils/access.ts` with `isOfficer`, `scopeFacilities`
  (officers: own `facility_id` only) and `canViewPage` (`reports` hidden from
  officers; `users` administrator only).
- Inventory, Forecasts, Stockout Risk, Scenario Analysis, Medicine Detail and
  Consumption Log use `scopeFacilities` for selectors and defaults.
  Consumption Log's own filtering was replaced; officer placeholders hidden.
- Sidebar filters navigation with `canViewPage`; App falls back to Dashboard
  for forbidden pages and guards navigation.
- Officers get neither ForecastEvaluationPanel nor AggregateEvaluationPanel on
  Forecasts. Dashboard skips aggregate evaluation and hides "Forecasting
  performance" and the Decision Analytics shortcut.
- `useAuth` returns anonymous session outside `AuthProvider` so existing
  standalone page tests stay safe; authenticated behaviour is unchanged.
- No backend, API client, schema, styling or non-scoped page changes.
## Files
- `frontend/src/utils/access.ts`, `frontend/src/App.tsx`
- `frontend/src/components/layout/Sidebar.tsx`, `context/AuthContext.tsx`
- `frontend/src/pages/` (`Inventory`, `Forecasts`, `StockoutRisk`,
  `ScenarioAnalysis`, `MedicineDetail`, `Dashboard`, `ConsumptionLog`)
- `frontend/src/test/officer-access.test.tsx`, this phase document
## Tests
Added 7 tests for officer/manager facility selectors, officer/manager/admin
sidebars, and officer Forecasts/Dashboard evaluation calls. Before the fix:
5 failed, 2 passed as expected. Final: `npm test` 49 passed; `npm run lint`
exit 0, no new warnings (20 existing); `npm run build` passed;
`ruff check .` passed; `pytest -q` with PostgreSQL test URL: 123 passed,
1 warning, 0 skipped.
## Known Limitations
Backend facility isolation remains incomplete on some list/analytics endpoints
(earlier phases). Redistribution, Transfer Tracking and Facilities names are
intentionally unfiltered.

