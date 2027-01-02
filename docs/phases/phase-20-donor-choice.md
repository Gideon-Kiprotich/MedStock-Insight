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
    3. larger available surplus;
    4. facility id (`str(facility_id)`).
  - Takes from donors in order until the shortage is covered, uses at most three
    donors, never exceeds a donor's available surplus, and skips quantities
    below one unit.
  - Creates one ordinary `PENDING_REVIEW` recommendation per donor, all added
    and committed together with rollback on any failure.
  - Locks the medicine row with an exclusive `SELECT ... FOR UPDATE` so two
    concurrent plans cannot promise the same surplus twice.
  - Records `rank`, `reason`, `distance_km`, `expiry_date_used`,
    `uncovered_shortage`, and `shortage_left_uncovered` in
    `constraint_results`, and uses `PLAN_CALCULATION_VERSION =
    "redistribution-1.3"`.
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
  reason, and uncovered amount, plus the plan's covered and uncovered shortage.

### Evaluation
- Added `donor_choice_comparison` and `DonorChoiceMetrics` to
  `app/services/evaluation_report.py`, comparing:
  - **Largest single donor** — existing single-donor behavior;
  - **Nearest, up to 3 donors** — distance ordering, missing coordinates last,
    then larger remaining surplus, then facility id, at most three donors,
    skipping quantities below one unit.
- Coverage, unsafe donor rate, and donor transfer counts use the same
  simulation definitions as the existing redistribution evaluation. Mean
  straight-line distance is reported across simulated transfers with
  coordinates available.
- Added `scripts/build_donor_choice.py`, which runs only `rop` and `ma7` with
  step `7` and writes a separate report. Existing evaluation functions,
  tables, and `docs/evaluation/results.md` were not changed.
- Generated `docs/evaluation/donor-choice.md` on a fresh disposable PostgreSQL
  database seeded with `--as-of 2026-12-30`.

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
New tests were written first and confirmed failing before implementation:
- Backend collection failed with `ImportError: cannot import name
  'PLAN_CALCULATION_VERSION'` for `tests/test_donor_plan.py` and
  `ImportError: cannot import name 'donor_choice_comparison'` for
  `tests/test_donor_choice_evaluation.py`.
- Frontend failed because `Generate donor plan` was not present in
  `RedistributionPage`.

New coverage:
- Backend `tests/test_donor_plan.py` (16 tests): expiry priority and 90-day
  boundary, expired/over-90-day exclusion, distance and missing coordinates,
  surplus and facility-id tie-breaks, haversine distance, one to three donors,
  partial coverage and uncovered shortage, sub-unit skipping, atomic rollback,
  unchanged old endpoint/version, permissions, and plan API response.
- Backend `tests/test_donor_plan_postgres.py` (1 test): real PostgreSQL
  concurrent plans do not promise the same surplus twice.
- Backend `tests/test_donor_choice_evaluation.py` (4 tests): policy comparison,
  missing-coordinate ordering/distance, tie-breaks and sub-unit skipping, and
  separate CLI report generation for `rop`/`ma7` step `7`.
- Frontend `frontend/src/test/donor-plan.test.tsx` (1 test): primary donor-plan
  action and donor detail display.

No existing tests were edited.

## Verification
- `uv run pytest -q` with `MEDSTOCK_POSTGRES_TEST_URL` pointing at a disposable
  `phase11_...` database: **293 passed** (including PostgreSQL concurrency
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
| ROP | Largest single donor | 0.882 | 0.010 | 6.141 |
| ROP | Nearest, up to 3 donors | 0.919 | 0.039 | 3.750 |
| MA7 | Largest single donor | 0.851 | 0.032 | 6.221 |
| MA7 | Nearest, up to 3 donors | 0.868 | 0.129 | 3.717 |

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
