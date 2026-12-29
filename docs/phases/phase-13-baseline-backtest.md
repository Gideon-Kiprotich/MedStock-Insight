# Phase 13: Reorder-Point Baseline vs Forecast Warning Backtest

## Problem
Phase 14 will report summary metrics comparing the reorder-point rule against the
existing moving-average and random-forest warnings. Before those metrics exist, the
system needs a read-only replay that records, for historical as-of dates, what each
method would have warned and what actually happened. The replay must not mutate
inventory, create forecasts, or depend on future data.

## Change
- Added `app/services/backtest.py` with the replay logic:
  - Series are facility-medicine pairs that have both a
    `facility_medicine_policies` row and an `inventory_balances` row.
  - As-of dates are every `step` days over the last `days` days, aligned backwards
    from the reference date. A series/date is only evaluated when the full lead-time
    window `d .. d + lead_time_days - 1` is already in the past
    (`d + lead_time_days <= reference_date`).
  - Stock at as-of date `d` is the reconstructed end-of-day balance of `d - 1`,
    derived from the maintained balance and the ledger. Demand history uses only
    days before `d`, with stockout correction from `build_demand_series`.
  - Methods all answer whether stock reaches safety stock within `L = lead_time_days`:
    - `rop`: mean of corrected demand over the previous 90 days; warn when
      `stock <= avg * L + safety_stock`. The stored `reorder_point` is never used.
    - `ma7` and `random_forest`: forecast `L` days with the same model functions the
      app uses (`_forecast_result` / `_moving_average_predict` /
      `_random_forest_predict`), then warn when
      `stock - cumulative forecast <= safety_stock`.
    - No purchase orders, receipts, or transfers are included in any method or the
      truth.
  - Truth is `stock` minus actual recorded `CONSUMPTION` ledger quantities for days
    `d .. d + L - 1`. If any day in that window is censored (end-of-day balance
    `<= 0`, so true demand is unknown), the series/date window is skipped. Skipped
    windows are counted and split into censored and insufficient-history reasons.
  - Every selected method is evaluated on the same cases. If any selected method
    lacks enough pre-`d` history (the 90-day ROP window, or the model's minimum
    history), the series/date is skipped for all methods.
  - Each row records `warned`, `actual_breach`, predicted/actual days to breach,
    predicted/actual shortage below safety stock, and `already_below`
    (`stock <= safety_stock` at `d`). `already_below` produces day 0 for breach
    timing and is warned by all methods.
  - `--max-series` samples series with a seeded `random.Random(seed).sample(...)`
    after sorting by facility and medicine code, so the same seed gives the same
    sample.
  - The backtest only reads from the session; it never adds, updates, commits, or
    deletes rows.
- Extended `_forecast_result` and `_random_forest_predict` in
  `app/services/forecasting.py` with optional keyword-only `compute_bounds` and
  `n_jobs` arguments. Defaults preserve existing app behavior. The backtest passes
  `compute_bounds=False, n_jobs=1` to skip the unused holdout/interval pass; the
  full-model point forecasts are unchanged (same hyperparameters and random seed).
- Added `scripts/run_backtest.py` CLI with `--days`, `--step`, `--methods`,
  `--max-series`, `--seed`, `--out`, and optional `--workers`. It prints per-series
  progress and writes one CSV row per series/date/method.
- CSV columns: `facility_id`, `facility_code`, `medicine_id`, `medicine_code`,
  `as_of_date`, `method`, `lead_time_days`, `stock`, `safety_stock`,
  `already_below`, `warned`, `actual_breach`, `predicted_days_to_breach`,
  `actual_days_to_breach`, `predicted_shortage`, `actual_shortage`.

## Files
- `app/services/backtest.py`
- `app/services/forecasting.py`
- `scripts/run_backtest.py`
- `tests/test_backtest.py`
- `docs/phases/phase-13-baseline-backtest.md`

## Tests
Added `tests/test_backtest.py` only (no existing tests edited), covering:
- hand-calculated ROP rule and truth trajectory, including ignoring the stored
  reorder point
- changing ledger data on or after `d` (with a consistent balance) leaves all
  method predictions at `d` unchanged
- a censored truth window is skipped and counted, and `already_below` is set with
  day-0 breach timing
- all methods share identical cases when history is insufficient
- the same `--max-series` seed gives the same sample and rows
- the database is unchanged after a run (all table snapshots equal, no pending
  session changes)

Failing first before implementation:
```text
tests/test_backtest.py:21: in <module>
    from app.services.backtest import run_backtest
E   ModuleNotFoundError: No module named 'app.services.backtest'
ERROR collecting tests/test_backtest.py
1 error in 0.54s
```

After implementation:
- `tests/test_backtest.py`: 6 passed
- Focused forecast/stockout regression run: 20 passed

## Verification
- `uv run --env-file .env pytest -q`: 173 passed, 4 skipped, 1 warning
- `uv run ruff check .`: passed
- `npm --prefix frontend run lint`: passed (existing warnings only)
- `npm --prefix frontend test`: 11 files, 57 tests passed
- `npm --prefix frontend run build`: passed
- Seeded database run:
  `uv run --env-file .env python scripts/run_backtest.py --days 180 --step 7
  --methods rop ma7 random_forest --max-series 30 --out /tmp/medstock-backtest.csv`
  - Runtime: 111.62s
  - Rows written: 2160 CSV data rows (30 series x 24 as-of dates x 3 methods)
  - Skipped windows: 0 (censored=0, insufficient_history=0)
  - Result file was written to `/tmp` and is not committed.

## Known Limitations
- Demand and operational history are seeded synthetic data; results are not
  evidence about real facility demand.
- No deliveries, receipts, purchase orders, or transfers are included in method
  projections or truth. Projections only subtract demand.
- Lead time is treated as an exact deterministic number of days from policy;
  delivery variability and late arrivals are not modeled.
- Stockout correction and censoring depend on ledger/balance consistency and the
  existing `build_demand_series` reconstruction rules.
- The random-forest backtest is computationally heavier than the baseline; the CLI
  optionally parallelizes series across worker processes, while the service default
  stays single-process for deterministic embedding and tests.
- As-of history is capped at 90 days for all methods in this phase; a shorter
  available history is skipped when it is below a selected method's minimum.
- The seeded 30-series sample had no censored truth windows in its last-180-day
  windows, so censored skipping was verified by unit test rather than that run.
- Summary metrics and comparisons are deferred to Phase 14; Phase 13 emits only
  per-case CSV rows. There is no UI.
