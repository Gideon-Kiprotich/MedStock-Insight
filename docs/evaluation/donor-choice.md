# Phase 20 Donor Choice Evaluation

- **Date:** 2027-01-02
- **As-of date:** 2026-12-30
- **First consumption date:** 2024-12-31
- **Last consumption date:** 2026-12-30
- **Seed command:** `uv run --env-file .env python scripts/seed.py --as-of 2026-12-30`
- **Data statement:** **Synthetic data** — facilities and medicines are reference rows from KMHFR/KEML, while inventory, users, orders, transfers, consumption history and all results are synthetic demonstration data. Results are not evidence about real facility demand or clinical performance.
- **Separate report:** This report is separate from `docs/evaluation/results.md`; existing evaluation tables and numbers are unchanged.

## Exact commands

```sh
uv sync --extra dev --extra report
uv run --env-file .env python scripts/seed.py --as-of 2026-12-30
uv run --env-file .env python scripts/build_donor_choice.py --out docs/evaluation/donor-choice.md --as-of 2026-12-30 --days 180 --step 7 --methods rop ma7 --workers 8
```

## Run

| As-of date | Days | Step | Methods | Series | Cases | Rows | Skipped windows | Runtime |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-30 | 180 | 7 | ROP, MA7 | 248 | 5952 | 11904 | 0 | 15.75s |

## Donor choice comparison

All three policies use the same simulated per-date, per-medicine donor surplus (`stock - predicted_demand - safety_stock`, transfer-eligible active facilities only), destination ordering (largest predicted shortage first), actual-shortage coverage, and unsafe-donor definition as the existing redistribution simulation. Per destination, coverage counts `min(total quantity from all donors, actual shortage)` once, so multiple donor transfers cannot count the same destination shortage more than once. **Single donor** is the existing largest single donor behavior (largest remaining surplus, facility-id tie-break). **Plan without margin** and **Plan with margin** follow the nearest, up to 3 donors policy: order donors by straight-line haversine distance with missing coordinates last, then larger remaining surplus, then facility id; take from at most three donors per destination, never exceed remaining donor surplus, and skip quantities below one unit. **Plan with margin** first reserves three days of the donor's average daily forecast demand (`3 * predicted_demand / lead_time_days`, zero when lead time is not positive), clamps the remaining plan surplus at zero, and uses that plan surplus for donor eligibility, ordering and transfer quantities.

**Batch expiry is not simulated in this comparison.** No expiry dates or batch quantities are loaded; the nearest policies are distance-only. Mean distance is the straight-line distance in kilometres across simulated donor transfers with coordinates available for both facilities; transfers with missing coordinates are excluded from that mean (and the count of transfers with distance is shown).

| Method | Policy | Covered actual shortage | Actual shortage | Coverage | Donor transfers | Unsafe donor transfers | Unsafe donor rate | Mean distance (km) | Transfers with distance |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ROP | Single donor | 56348.29 | 63912.00 | 0.882 | 1085 | 11 | 0.010 | 6.141 | 1085 |
| ROP | Plan without margin | 56684.40 | 63912.00 | 0.887 | 1323 | 52 | 0.039 | 3.750 | 1323 |
| ROP | Plan with margin | 55573.05 | 63912.00 | 0.870 | 1285 | 2 | 0.002 | 3.839 | 1285 |
| MA7 | Single donor | 54376.56 | 63912.00 | 0.851 | 1016 | 33 | 0.032 | 6.221 | 1016 |
| MA7 | Plan without margin | 54689.42 | 63912.00 | 0.856 | 1238 | 160 | 0.129 | 3.717 | 1238 |
| MA7 | Plan with margin | 53799.08 | 63912.00 | 0.842 | 1207 | 18 | 0.015 | 3.795 | 1207 |

## Notes and limitations

- All operational history is synthetic demonstration data; these tables describe simulation behavior only.
- Distance is straight-line haversine distance between facility coordinates, not road distance, travel time, or transport cost.
- Batch expiry is not simulated; the comparison does not check whether expiring stock can be used in time.
- The plan policies use at most three donors per destination and are a deterministic feasible allocation, not an optimisation.
- The plan-with-margin policy reserves three days of donor forecast demand before allocating surplus; other margin values are not evaluated.
- Shortage and coverage totals add quantities across medicines and therefore mix medicine units; they are aggregate simulation indicators, not unit-normalised physical totals.
