# Phase 14 Evaluation Results

- **Date:** 2026-12-30
- **As-of date:** 2026-12-30
- **First consumption date:** 2024-12-31
- **Last consumption date:** 2026-12-30
- **Seed command:** `uv run --env-file .env python scripts/seed.py --as-of 2026-12-30`
- **Seeds:** series sample seed `20260930`; bootstrap seed `20260930` (1000 rounds)
- **Data statement:** **Synthetic data** — facilities and medicines are reference rows from KMHFR/KEML, while inventory, users, orders, transfers, consumption history and all results are synthetic demonstration data. Results are not evidence about real facility demand or clinical performance.
- **Standing:** Methods, thresholds, seeds and definitions were not tuned to improve results. Methods are only compared within the same run.

## Exact commands

```sh
uv sync --extra dev --extra report
uv run --env-file .env python scripts/seed.py --as-of 2026-12-30
uv run --env-file .env python scripts/build_evaluation.py --out-dir docs/evaluation --as-of 2026-12-30 --days 180 --sample-size 30 --seed 20260930 --bootstrap-seed 20260930 --rounds 1000 --workers 8
```

The report builder runs the following read-only backtest runs directly (equivalent CSV commands are shown for reference; raw CSVs are not committed):

```sh
# Run a: all series, step 7, all three methods
uv run --env-file .env python scripts/run_backtest.py --as-of 2026-12-30 --days 180 --step 7 --methods rop ma7 random_forest --out /tmp/medstock-run-a.csv
# Run b: all series, step 1, rop and ma7
uv run --env-file .env python scripts/run_backtest.py --as-of 2026-12-30 --days 180 --step 1 --methods rop ma7 --out /tmp/medstock-run-b.csv
# Run c: seeded 30-series sample, step 1, all three methods
uv run --env-file .env python scripts/run_backtest.py --as-of 2026-12-30 --days 180 --step 1 --methods rop ma7 random_forest --max-series 30 --seed 20260930 --out /tmp/medstock-run-c.csv
```

## Runs

| Run | Definition | Step | Methods | Series | Cases | Skipped windows | Runtime |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Run a | All series, step 7, all three methods | 7 | ROP, MA7, Random Forest | 248 | 5952 | 0 | 906.67s |
| Run b | All series, step 1, ROP and MA7 | 1 | ROP, MA7 | 248 | 41416 | 0 | 27.88s |
| Run c | Seeded 30-series sample, step 1, all three methods | 1 | ROP, MA7, Random Forest | 30 | 5010 | 0 | 813.26s |

A case is one facility-medicine series and as-of date. Every selected method is evaluated on the same cases within a run.

## 1. Warning classification and 95% intervals

Warnings exclude `already_below` cases. Precision is `TP / (TP + FP)`, recall is `TP / (TP + FN)`, and F1 is the harmonic mean of precision and recall; undefined ratios are `n/a`. Intervals are percentile 95% bootstrap intervals from 1000 rounds resampling whole facility-medicine series with replacement (shared resamples across methods, seed `20260930`). Recall differences are each method minus ROP within the same run.

| Run | Series | Cases | Method | TP | FP | FN | TN | Precision | Precision 95% CI | Recall | Recall 95% CI | F1 | Recall - ROP | Recall diff 95% CI |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Run a | 248 | 5952 | ROP | 785 | 83 | 20 | 4775 | 0.904 | [0.885, 0.921] | 0.975 | [0.965, 0.985] | 0.938 | 0.000 | [0.000, 0.000] |
| Run a | 248 | 5952 | MA7 | 748 | 29 | 57 | 4829 | 0.963 | [0.950, 0.974] | 0.929 | [0.911, 0.947] | 0.946 | -0.046 | [-0.063, -0.031] |
| Run a | 248 | 5952 | Random Forest | 774 | 71 | 31 | 4787 | 0.916 | [0.899, 0.933] | 0.961 | [0.948, 0.973] | 0.938 | -0.014 | [-0.022, -0.006] |
| Run b | 248 | 41416 | ROP | 5972 | 583 | 146 | 32599 | 0.911 | [0.903, 0.918] | 0.976 | [0.971, 0.981] | 0.942 | 0.000 | [0.000, 0.000] |
| Run b | 248 | 41416 | MA7 | 5768 | 357 | 350 | 32825 | 0.942 | [0.934, 0.949] | 0.943 | [0.934, 0.951] | 0.942 | -0.033 | [-0.041, -0.027] |
| Run c | 30 | 5010 | ROP | 845 | 92 | 23 | 3742 | 0.902 | [0.881, 0.919] | 0.974 | [0.963, 0.984] | 0.936 | 0.000 | [0.000, 0.000] |
| Run c | 30 | 5010 | MA7 | 826 | 60 | 42 | 3774 | 0.932 | [0.914, 0.947] | 0.952 | [0.926, 0.975] | 0.942 | -0.022 | [-0.041, -0.005] |
| Run c | 30 | 5010 | Random Forest | 833 | 74 | 35 | 3760 | 0.918 | [0.902, 0.932] | 0.960 | [0.942, 0.977] | 0.939 | -0.014 | [-0.026, -0.003] |

## 2. Warning days (daily-step runs)

An event is a distinct series and actual breach date. Warning days are the breach date minus the earliest as-of date that warned for that event. Detected events have at least one warning; missed events have none. These metrics use only daily-step runs, and the maximum possible warning days is the policy lead time (not a fixed constant across series).

| Run | Series | Cases | Method | Detected | Missed | Mean warning days | Median warning days |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Run b (daily) | 248 | 41416 | ROP | 663 | 17 | 12.406 | 14.000 |
| Run b (daily) | 248 | 41416 | MA7 | 657 | 23 | 12.119 | 13.000 |
| Run c (daily) | 30 | 5010 | ROP | 101 | 3 | 12.188 | 14.000 |
| Run c (daily) | 30 | 5010 | MA7 | 100 | 4 | 12.040 | 14.000 |
| Run c (daily) | 30 | 5010 | Random Forest | 97 | 7 | 12.062 | 14.000 |

## 3. Days-to-breach error and shortage error

Days-to-breach MAE uses true positives (warned and actual breach, excluding `already_below`). Shortage error over actual breaches is `sum(|predicted_shortage - actual_shortage|) / sum(actual_shortage)`; it is `n/a` if the actual-shortage denominator is zero.

| Run | Series | Cases | Method | True positives | Days-to-breach MAE | Shortage error |
| --- | --- | --- | --- | --- | --- | --- |
| Run a | 248 | 5952 | ROP | 785 | 0.722 | 0.157 |
| Run a | 248 | 5952 | MA7 | 748 | 0.722 | 0.124 |
| Run a | 248 | 5952 | Random Forest | 774 | 0.762 | 0.148 |
| Run b | 248 | 41416 | ROP | 5972 | 0.730 | 0.157 |
| Run b | 248 | 41416 | MA7 | 5768 | 0.746 | 0.142 |
| Run c | 30 | 5010 | ROP | 845 | 0.775 | 0.163 |
| Run c | 30 | 5010 | MA7 | 826 | 0.752 | 0.147 |
| Run c | 30 | 5010 | Random Forest | 833 | 0.747 | 0.147 |

## 4. Redistribution coverage (all-series runs only)

Coverage is simulated per as-of date and medicine only for runs that include every series. Donor surplus is `stock - predicted_demand - safety_stock`, using transfer-eligible active facilities only. Destinations are taken by largest predicted shortage; each gets one donor with the largest remaining surplus (facility-id tie-break as in the app), quantity `min(surplus, shortage)`, and that donor's surplus is reduced. Coverage is the share of actual shortage covered; the unsafe donor rate is the share of donor transfers where `stock - quantity - actual_demand <= safety_stock` after the donor's simulated transfers.

| Run | Series | Cases | Method | Covered actual shortage | Actual shortage | Coverage | Donor transfers | Unsafe donor transfers | Unsafe donor rate |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Run a | 248 | 5952 | ROP | 56348.29 | 63912.00 | 0.882 | 1085 | 11 | 0.010 |
| Run a | 248 | 5952 | MA7 | 54376.56 | 63912.00 | 0.851 | 1016 | 33 | 0.032 |
| Run a | 248 | 5952 | Random Forest | 55415.57 | 63912.00 | 0.867 | 1069 | 13 | 0.012 |
| Run b | 248 | 41416 | ROP | 407010.53 | 473635.00 | 0.859 | 8020 | 89 | 0.011 |
| Run b | 248 | 41416 | MA7 | 394834.14 | 473635.00 | 0.834 | 7702 | 326 | 0.042 |

## 5. Existing MA7 vs Random Forest forecast error

These are the existing pooled 14-day holdout metrics from the same MA7 and Random Forest forecast functions (pooled absolute error / actual consumption). They are a separate holdout evaluation, not one of the three warning backtest runs.

| Run / source | Series | Cases (observations) | Model | MAE | RMSE | WAPE |
| --- | --- | --- | --- | --- | --- | --- |
| Existing 14-day holdout | 248 | 3471 | MA7 | 2.8807 | 4.5399 | 38.16% |
| Existing 14-day holdout | 248 | 3471 | Random Forest | 1.9627 | 3.5335 | 26.00% |

## Charts

![Warning precision and recall with 95% series-bootstrap intervals.](precision_recall.png)

*Warning precision and recall with 95% series-bootstrap intervals.*

![Mean and median warning days by event for daily-step runs.](warning_days.png)

*Mean and median warning days by event for daily-step runs.*

![Shortage error over actual breaches by run and method.](shortage_error.png)

*Shortage error over actual breaches by run and method.*

![Simulated redistribution coverage and unsafe donor rate for all-series runs.](redistribution_coverage.png)

*Simulated redistribution coverage and unsafe donor rate for all-series runs.*

## Notes and limitations

- All operational history is synthetic demonstration data; these tables describe simulation behavior only.
- The warning backtest excludes deliveries, receipts, purchase orders and transfers from both predictions and truth, and skips censored stockout truth windows and insufficient-history cases.
- Bootstrap intervals resample whole facility-medicine series; undefined resample metrics are omitted from percentile calculation, and if a metric is never defined it is reported as `n/a`.
- Redistribution coverage is a deterministic simulated allocation, not an executed transfer or an optimisation, and is only computed for all-series runs.
- Shortage and coverage totals add quantities across medicines and therefore mix medicine units; they are aggregate simulation indicators, not unit-normalised physical totals.
- Raw CSV outputs are written only to temporary paths if the reference CLI commands are run and are not committed.
