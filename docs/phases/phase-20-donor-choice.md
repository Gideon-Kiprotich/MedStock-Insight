# Phase 20: Smarter Donor Choice

## Problem
Redistribution recommendation generation considered only one donor: the eligible
facility with the largest available surplus. That could select a distant donor
even when closer donors collectively covered the destination shortage, and it
ignored stock approaching expiry. Reviewers also had no way to generate a
multi-donor plan from the Redistribution page, while the evaluation report did
not compare single-donor and multi-donor donor choice.

## Change
### Backend
- Added `app/services/geo.py` with a straight-line haversine distance helper
  (`EARTH_RADIUS_KM = 6371.0088`) and a facility-coordinate distance helper that
  returns `None` when either facility lacks coordinates.
- Added `generate_donor_plan` in `app/services/redistribution.py`:
  - Uses the existing eligibility and stock-position calculations
    (`_get_position`, active transfer-eligible facilities, same surplus and
    shortage formulas) as single-donor generation.
  - Orders candidate donors by:
    1. unexpired batch with positive quantity expiring within 90 days
       (`today <= expiry <= today + 90 days`), earliest expiry first;
    2. straight-line haversine distance, missing coordinates last;
    3. larger plan surplus after the donor margin;
    4. facility id (`str(facility_id)`).
  - Reserves a three-day donor margin (`PLAN_DONOR_MARGIN_DAYS = 3`) before
    planning: plan surplus is the donor's current available surplus minus
    `3 × average daily forecast demand`, never below zero. The single-donor
    endpoint is unchanged.
  - Takes from donors in order until the shortage is covered, uses at most three
    donors, never exceeds a donor's plan surplus, and skips quantities below
    one unit.
  - Creates one ordinary `PENDING_REVIEW` recommendation per donor, all added
    and committed together with rollback on any failure.
  - Locks the medicine row with an exclusive `SELECT ... FOR UPDATE` so two
    concurrent plans cannot promise the same surplus twice.
  - Records `rank`, `reason`, `distance_km`, `expiry_date_used`,
    `uncovered_shortage`, `shortage_left_uncovered`, `donor_margin_days`,
    `donor_margin_units`, and `plan_surplus_units` in `constraint_results`, and
    uses `PLAN_CALCULATION_VERSION = "redistribution-1.3"`.
  - Leaves existing `generate_recommendation` behavior and
    `CALCULATION_VERSION = "redistribution-1.2"` unchanged.
- Added `POST /api/v1/redistributions/recommendations/generate-plan` for
  `ADMINISTRATOR` and `SUPPLY_CHAIN_MANAGER` roles, returning the plan summary
  and its recommendations. Added `RedistributionPlanRequest` and
  `RedistributionPlanResponse` schemas.

### Frontend
- Added `generateDonorPlan` to `frontend/src/api/client.ts` and
  `RedistributionPlan` types in `frontend/src/types/api.ts`.
- On `RedistributionPage`, made **Generate donor plan** the primary action and
  kept single-donor **Generate Recommendation** as a secondary action.
- Added a donor plan result panel showing each donor's quantity, distance,
  three-day margin (days and units), reason, and uncovered amount, plus the
  plan's covered and uncovered shortage.

### Evaluation
- Added `donor_choice_comparison` and `DonorChoiceMetrics` to
  `app/services/evaluation_report.py`, comparing:
  - **Single donor** — existing largest single donor behavior;
  - **Plan without margin** — nearest, up to 3 donors distance ordering,
    missing coordinates last, then larger remaining surplus, then facility id,
    at most three donors, skipping quantities below one unit;
  - **Plan with margin** — same nearest plan rules, but each donor's remaining
    surplus first reserves `3 × predicted_demand / lead_time_days` (zero when
    lead time is not positive), clamped at zero.
- Coverage counts, per destination, `min(total quantity from all donors,
  actual shortage)` once so multi-donor transfers cannot overcount the same
  shortage. Unsafe donor rate and donor transfer counts use the same simulation
  definitions as the existing redistribution evaluation. Mean straight-line
  distance is reported across simulated transfers with coordinates available.
- Added `scripts/build_donor_choice.py`, which runs only `rop` and `ma7` with
  step `7` and writes a separate report. Existing evaluation functions,
  tables, and `docs/evaluation/results.md` were not changed.
- Generated `docs/evaluation/donor-choice.md` on a fresh disposable PostgreSQL
  database seeded with `--as-of 2026-12-30`.

### Follow-up fix: plan coverage and donor margin
- Fixed multi-donor coverage overcounting in `_donor_choice_metrics`: quantity
  from all selected donors for a destination is accumulated and counted once
  against that destination's actual shortage.
- Added the three-day margin to donor plans only (single-donor generation and
  `CALCULATION_VERSION = "redistribution-1.2"` remain unchanged). The margin is
  stored in `constraint_results` and displayed in the donor-plan result panel.
- Added the **Plan with margin** evaluation policy and rebuilt
  `docs/evaluation/donor-choice.md` with three rows per method on a fresh
  disposable PostgreSQL database seeded `--as-of 2026-12-30` (`rop`, `ma7`,
  step `7`). `docs/evaluation/results.md` is unchanged.

## Files
- `app/services/geo.py` (new)
- `app/services/redistribution.py`
- `app/schemas/redistributions.py`
- `app/api/routes/redistributions.py`
- `app/services/evaluation_report.py`
- `scripts/build_donor_choice.py` (new)
- `frontend/src/types/api.ts`
- `frontend/src/api/client.ts`
- `frontend/src/pages/RedistributionPage.tsx`
- `tests/test_donor_plan.py` (new)
- `tests/test_donor_plan_postgres.py` (new)
- `tests/test_donor_choice_evaluation.py` (new)
- `frontend/src/test/donor-plan.test.tsx` (new)
- `docs/evaluation/donor-choice.md` (new)
- `docs/phases/phase-20-donor-choice.md` (new)

## Tests
Original phase tests were written first and confirmed failing before
implementation:
- Backend collection failed with `ImportError: cannot import name
  'PLAN_CALCULATION_VERSION'` for `tests/test_donor_plan.py` and
  `ImportError: cannot import name 'donor_choice_comparison'` for
  `tests/test_donor_choice_evaluation.py`.
- Frontend failed because `Generate donor plan` was not present in
  `RedistributionPage`.

Follow-up tests were written first and confirmed failing:
- Backend collection failed with `ImportError: cannot import name
  'PLAN_DONOR_MARGIN_DAYS'`.
- `test_nearest_plan_coverage_counts_destination_actual_shortage_once` failed
  with `6.0 == 3.0 ± 3.0e-06` (coverage overcounted two donors).
- `test_plan_with_margin_reserves_three_days_of_donor_forecast_demand` failed
  with `KeyError: 'nearest_up_to_3_with_margin'`.
- Frontend failed because `Margin: 3 days` was not displayed.

Coverage:
- Backend `tests/test_donor_plan.py` (20 tests): original plan tests plus
  margin calculation/recording, zero clamp and zero-surplus skipping, post-margin
  ordering, and unchanged single-donor generation without margin.
- Backend `tests/test_donor_plan_postgres.py` (1 test): real PostgreSQL
  concurrent plans do not promise the same surplus twice.
- Backend `tests/test_donor_choice_evaluation.py` (6 tests): policy comparison,
  missing-coordinate ordering/distance, destination coverage counted once with
  two donors, margin policy, tie-breaks and sub-unit skipping, and separate CLI
  report generation for `rop`/`ma7` step `7`.
- Frontend `frontend/src/test/donor-plan.test.tsx` (1 test): primary donor-plan
  action, donor detail display, and margin display.

No older tests were edited; only Phase 20-added tests were updated.

## Verification
- `uv run pytest -q` with `MEDSTOCK_POSTGRES_TEST_URL` pointing at a disposable
  `phase11_...` database: **299 passed** (including PostgreSQL concurrency
  test).
- `uv run ruff check .`: **All checks passed**.
- `npm --prefix frontend run lint`: passed (existing warnings only).
- `npm --prefix frontend test`: **97 passed / 18 files**.
- `npm --prefix frontend run build`: passed.
- Evaluation report generated with:
  ```sh
  uv run python scripts/build_donor_choice.py --out docs/evaluation/donor-choice.md \
    --as-of 2026-12-30 --days 180 --step 7 --methods rop ma7 --workers 8
  ```

### Donor choice comparison (from `docs/evaluation/donor-choice.md`)
| Method | Policy | Coverage | Unsafe donor rate | Mean distance (km) |
| --- | --- | --- | --- | --- |
| ROP | Single donor | 0.882 | 0.010 | 6.141 |
| ROP | Plan without margin | 0.887 | 0.039 | 3.750 |
| ROP | Plan with margin | 0.870 | 0.002 | 3.839 |
| MA7 | Single donor | 0.851 | 0.032 | 6.221 |
| MA7 | Plan without margin | 0.856 | 0.129 | 3.717 |
| MA7 | Plan with margin | 0.842 | 0.015 | 3.795 |

Coverage and mean distance are reported in full in `docs/evaluation/donor-choice.md`;
the synthetic-data caveat applies.

## Known limitations
- Distance is straight-line haversine distance between facility coordinates,
  not road distance, travel time, or transport cost.
- The donor plan does not check whether expiring stock can actually be used in
  time; the evaluation comparison does not simulate expiry at all.
- The nearest-up-to-three evaluation policy is a deterministic feasible
  allocation, not an optimisation.
- Facility-level read isolation remains incomplete across other endpoints as
  documented in the repository guidelines; the new plan endpoint follows the
  existing redistribution route authorization pattern.
- Only the fixed three-day donor margin is evaluated; other margin values were
  not tested or tuned.
