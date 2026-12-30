# Phase 14: Evaluation Results for the Report

## Problem
The Phase 13 backtest emitted only per-case CSV rows. The report needs read-only
summary tables and charts comparing the reorder-point baseline with MA7 and
Random Forest warnings, plus warning timing, shortage error, redistribution
coverage, and the existing MA7 vs Random Forest forecast error results. Methods,
thresholds and seeds must not be tuned, undefined ratios must be reported as
`n/a` rather than zero, and raw CSVs must not be committed.

## Change
- Extended backtest rows in `app/services/backtest.py` with `predicted_demand`
  and `actual_demand` (lead-time totals) and added both columns to the CSV
  output. Existing prediction logic and fields were unchanged.
- Added `app/services/evaluation_report.py` with read-only metrics:
  - confusion matrix counts, precision, recall and F1 excluding
    `already_below` cases, returning `None`/`n/a` for zero denominators
  - seeded 95% percentile bootstrap intervals (1000 rounds by default)
    resampling whole facility-medicine series with shared resamples across
    methods, including recall difference versus ROP
  - warning-day metrics grouping events by series and actual breach date,
    reporting detected/missed events and mean/median days
  - days-to-breach MAE over true positives and shortage error over actual
    breaches
  - redistribution coverage per as-of date and medicine for all-series runs,
    using donor surplus `stock - predicted_demand - safety_stock` for
    transfer-eligible active facilities, largest-shortage destinations, one
    donor per destination with the app's facility-id tie-break, residual donor
    surplus reduction, and unsafe donor rate
  - read-only MA7/Random Forest forecast error metrics (MAE, RMSE, WAPE)
    matching the existing 14-day holdout definition, with optional parallel
    workers
- Added `scripts/build_evaluation.py` with `--out-dir` and run parameters. It
  runs the three required read-only runs, prints progress, writes
  `results.md`, and generates four PNG charts with matplotlib.
- Added `matplotlib` only to a new optional `report` dependency group in
  `pyproject.toml` (lockfile updated).

## Runs and Output
- Run a: all series, step 7, ROP/MA7/Random Forest (248 series, 5944 cases)
- Run b: all series, step 1, ROP/MA7 (248 series, 41363 cases)
- Run c: seeded 30-series sample, step 1, all three methods (30 series, 5010
  cases)

Outputs committed under `docs/evaluation/`: `results.md`,
`precision_recall.png`, `warning_days.png`, `shortage_error.png`,
`redistribution_coverage.png`. Raw CSV files are not committed.

## Files
- `app/services/backtest.py`
- `app/services/evaluation_report.py`
- `scripts/build_evaluation.py`
- `tests/test_evaluation_report.py`
- `pyproject.toml`, `uv.lock`
- `docs/evaluation/results.md` and the four PNG charts
- `docs/phases/phase-14-evaluation.md`

## Tests
Added `tests/test_evaluation_report.py` only (no existing tests edited),
covering hand-calculated cases for every metric, zero denominators and `n/a`,
warning-day event grouping, donor surplus not reused, app donor tie-break,
repeatable seeded bootstrap, read-only forecast error metrics, and new
lead-time demand totals without changing predictions.

Failing first before implementation:
```text
tests/test_evaluation_report.py:21: in <module>
    from app.services.evaluation_report import (
E   ModuleNotFoundError: No module named 'app.services.evaluation_report'
ERROR collecting tests/test_evaluation_report.py
1 error in 2.43s
```

## Verification
- `uv run --env-file .env pytest -q`: 181 passed, 4 skipped, 1 warning
- `uv run ruff check .`: passed
- `npm --prefix frontend run lint`: passed (existing warnings only)
- `npm --prefix frontend test`: 11 files, 57 tests passed
- `npm --prefix frontend run build`: passed
- Report run:
  `uv run --env-file .env python scripts/build_evaluation.py --out-dir docs/evaluation --days 180 --sample-size 30 --seed 20260930 --bootstrap-seed 20260930 --rounds 1000 --workers 8`
  - Forecast error evaluation: 63.12s
  - Run a: 907.50s (248 series, 5944 cases, 17832 rows, 8 skipped windows)
  - Run b: 40.23s (248 series, 41363 cases, 82726 rows, 53 skipped windows)
  - Run c: 778.58s (30 series, 5010 cases, 15030 rows, 0 skipped windows)
  - Total runtime: 1801.59s

## Main Results
Run a (all series, step 7):

| Method | Precision [95% CI] | Recall [95% CI] | F1 | Days MAE | Shortage error |
| --- | --- | --- | --- | --- | --- |
| ROP | 0.739 [0.685, 0.791] | 0.988 [0.980, 0.996] | 0.845 | 0.701 | 0.262 |
| MA7 | 0.883 [0.857, 0.908] | 0.936 [0.919, 0.953] | 0.909 | 0.863 | 0.183 |
| Random Forest | 0.859 [0.830, 0.885] | 0.958 [0.943, 0.972] | 0.906 | 0.721 | 0.169 |

Full tables, warning-day metrics, redistribution coverage and forecast error
results are in `docs/evaluation/results.md`.

## Known Limitations
- Operational history is synthetic demonstration data; results are not
  evidence about real facility demand or clinical performance.
- The warning backtest excludes deliveries, receipts, purchase orders and
  transfers from predictions and truth, and skips censored stockout windows and
  insufficient-history cases.
- Bootstrap resamples may have undefined metrics; those rounds are omitted from
  percentile calculation, and intervals are percentile rather than BCa.
- Redistribution coverage is a deterministic simulated allocation, not an
  optimisation or executed transfer, and only covers all-series runs.
- Warning days use daily-step runs; the maximum possible warning days equals
  the policy lead time.
