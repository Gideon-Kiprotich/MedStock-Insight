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

## Follow-up Fix and Clean Rebuild
After the initial Phase 14 report, three corrections were requested:

- Warning-day events must be built only from rows with `already_below = false`.
  Previously an already-below case could contribute a zero-day event.
  `warning_days_metrics` now skips `row.already_below`.
- `scripts/run_backtest.py` and `scripts/build_evaluation.py` now accept
  `--as-of` (default today), which sets the last day of the backtest and of the
  forecast error window. `results.md` records the as-of date, the first and
  last consumption dates, the seed command and the mixed-medicine-units
  limitation.
- Evaluation outputs were rebuilt from a new disposable database
  `medstock_phase14_clean_20261230`: created empty, migrated with
  `alembic upgrade head`, and seeded with
  `DATABASE_URL=<clean database URL> uv run --env-file .env python scripts/seed.py --as-of 2026-12-30`.
  The existing `medstock` database was left untouched after read-only
  inspection.

The clean database contains 9 facilities, 51 medicines, 248 policies and
192104 transactions (181040 consumption rows, first consumption 2024-12-31,
last consumption 2026-12-30). Methods, thresholds and other metrics were not
changed.

## Runs and Output
Run on the clean database with `--as-of 2026-12-30`:
- Run a: all series, step 7, ROP/MA7/Random Forest (248 series, 5952 cases,
  17856 rows, 0 skipped windows)
- Run b: all series, step 1, ROP/MA7 (248 series, 41416 cases, 82832 rows,
  0 skipped windows)
- Run c: seeded 30-series sample, step 1, all three methods (30 series, 5010
  cases, 15030 rows, 0 skipped windows)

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
lead-time demand totals without changing predictions. The Phase 14 fix added
tests for `already_below` exclusion from warning days and for `--as-of` on both
CLI scripts (explicit date and default today).

Failing first before original implementation:
```text
tests/test_evaluation_report.py:21: in <module>
    from app.services.evaluation_report import (
E   ModuleNotFoundError: No module named 'app.services.evaluation_report'
ERROR collecting tests/test_evaluation_report.py
1 error in 2.43s
```

Failing first before the warning-day fix:
```text
tests/test_evaluation_report.py:345: in test_warning_days_ignores_already_below_rows
    assert metrics.detected == 0
E   assert 2 == 0
E    + where 2 = WarningDaysMetrics(detected=2, missed=0, mean_days=0.0, median_days=0.0).detected
FAILED tests/test_evaluation_report.py::test_warning_days_ignores_already_below_rows
1 failed in 2.34s
```

## Verification
- `uv run --env-file .env pytest -q`: 184 passed, 4 skipped, 1 warning
- `uv run ruff check .`: passed
- `npm --prefix frontend run lint`: passed (existing warnings only)
- `npm --prefix frontend test`: 11 files, 57 tests passed
- `npm --prefix frontend run build`: passed
- Clean report run with `--as-of 2026-12-30`:
  `DATABASE_URL=<clean database URL> uv run --env-file .env python scripts/build_evaluation.py --out-dir docs/evaluation --as-of 2026-12-30 --days 180 --sample-size 30 --seed 20260930 --bootstrap-seed 20260930 --rounds 1000 --workers 8`
  - Forecast error evaluation: 55.33s
  - Run a: 906.67s (248 series, 5952 cases, 17856 rows, 0 skipped windows)
  - Run b: 27.88s (248 series, 41416 cases, 82832 rows, 0 skipped windows)
  - Run c: 813.26s (30 series, 5010 cases, 15030 rows, 0 skipped windows)
  - Total runtime: 1806.02s

## Main Results
Run a (all series, step 7):

| Method | Precision [95% CI] | Recall [95% CI] | F1 | Days MAE | Shortage error |
| --- | --- | --- | --- | --- | --- |
| ROP | 0.904 [0.885, 0.921] | 0.975 [0.965, 0.985] | 0.938 | 0.722 | 0.157 |
| MA7 | 0.963 [0.950, 0.974] | 0.929 [0.911, 0.947] | 0.946 | 0.722 | 0.124 |
| Random Forest | 0.916 [0.899, 0.933] | 0.961 [0.948, 0.973] | 0.938 | 0.762 | 0.148 |

Run b (all series, step 1) warning days:

| Method | Detected | Missed | Mean warning days | Median warning days |
| --- | --- | --- | --- | --- |
| ROP | 663 | 17 | 12.406 | 14.000 |
| MA7 | 657 | 23 | 12.119 | 13.000 |

Run a (all series, step 7) redistribution coverage:

| Method | Coverage | Unsafe donor rate |
| --- | --- | --- |
| ROP | 0.882 | 0.010 |
| MA7 | 0.851 | 0.032 |
| Random Forest | 0.867 | 0.012 |

Full tables, run b/c metrics, warning-day metrics and forecast error results are
in `docs/evaluation/results.md`.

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
- Shortage and coverage totals add quantities across medicines and therefore
  mix medicine units; they are aggregate simulation indicators, not
  unit-normalised physical totals.
