# Phase 14 Evaluation Results

- **Date:** 2026-12-30
- **Seeds:** series sample seed `20260930`; bootstrap seed `20260930` (1000 rounds)
- **Data statement:** **Synthetic data** — facilities and medicines are reference rows from KMHFR/KEML, while inventory, users, orders, transfers, consumption history and all results are synthetic demonstration data. Results are not evidence about real facility demand or clinical performance.
- **Standing:** Methods, thresholds, seeds and definitions were not tuned to improve results. Methods are only compared within the same run.

## Exact commands

```sh
uv sync --extra dev --extra report
uv run --env-file .env python scripts/build_evaluation.py --out-dir docs/evaluation --days 180 --sample-size 30 --seed 20260930 --bootstrap-seed 20260930 --rounds 1000 --workers 8
```

The report builder runs the following read-only backtest runs directly (equivalent CSV commands are shown for reference; raw CSVs are not committed):

```sh
# Run a: all series, step 7, all three methods
uv run --env-file .env python scripts/run_backtest.py --days 180 --step 7 --methods rop ma7 random_forest --out /tmp/medstock-run-a.csv
# Run b: all series, step 1, rop and ma7
uv run --env-file .env python scripts/run_backtest.py --days 180 --step 1 --methods rop ma7 --out /tmp/medstock-run-b.csv
# Run c: seeded 30-series sample, step 1, all three methods
uv run --env-file .env python scripts/run_backtest.py --days 180 --step 1 --methods rop ma7 random_forest --max-series 30 --seed 20260930 --out /tmp/medstock-run-c.csv
```

## Runs

| Run | Definition | Step | Methods | Series | Cases | Skipped windows | Runtime |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Run a | All series, step 7, all three methods | 7 | ROP, MA7, Random Forest | 248 | 5944 | 8 | 907.50s |
| Run b | All series, step 1, ROP and MA7 | 1 | ROP, MA7 | 248 | 41363 | 53 | 40.23s |
| Run c | Seeded 30-series sample, step 1, all three methods | 1 | ROP, MA7, Random Forest | 30 | 5010 | 0 | 778.58s |

A case is one facility-medicine series and as-of date. Every selected method is evaluated on the same cases within a run.

## 1. Warning classification and 95% intervals

Warnings exclude `already_below` cases. Precision is `TP / (TP + FP)`, recall is `TP / (TP + FN)`, and F1 is the harmonic mean of precision and recall; undefined ratios are `n/a`. Intervals are percentile 95% bootstrap intervals from 1000 rounds resampling whole facility-medicine series with replacement (shared resamples across methods, seed `20260930`). Recall differences are each method minus ROP within the same run.

| Run | Series | Cases | Method | TP | FP | FN | TN | Precision | Precision 95% CI | Recall | Recall 95% CI | F1 | Recall - ROP | Recall diff 95% CI |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Run a | 248 | 5944 | ROP | 591 | 209 | 7 | 4851 | 0.739 | [0.685, 0.791] | 0.988 | [0.980, 0.996] | 0.845 | 0.000 | [0.000, 0.000] |
| Run a | 248 | 5944 | MA7 | 560 | 74 | 38 | 4986 | 0.883 | [0.857, 0.908] | 0.936 | [0.919, 0.953] | 0.909 | -0.052 | [-0.068, -0.036] |
| Run a | 248 | 5944 | Random Forest | 573 | 94 | 25 | 4966 | 0.859 | [0.830, 0.885] | 0.958 | [0.943, 0.972] | 0.906 | -0.030 | [-0.045, -0.018] |
| Run b | 248 | 41363 | ROP | 4205 | 1366 | 69 | 33738 | 0.755 | [0.706, 0.803] | 0.984 | [0.978, 0.989] | 0.854 | 0.000 | [0.000, 0.000] |
| Run b | 248 | 41363 | MA7 | 3999 | 540 | 275 | 34564 | 0.881 | [0.860, 0.901] | 0.936 | [0.927, 0.945] | 0.908 | -0.048 | [-0.056, -0.041] |
| Run c | 30 | 5010 | ROP | 725 | 229 | 2 | 3815 | 0.760 | [0.663, 0.878] | 0.997 | [0.994, 1.000] | 0.863 | 0.000 | [0.000, 0.000] |
| Run c | 30 | 5010 | MA7 | 695 | 106 | 32 | 3938 | 0.868 | [0.828, 0.909] | 0.956 | [0.940, 0.971] | 0.910 | -0.041 | [-0.057, -0.027] |
| Run c | 30 | 5010 | Random Forest | 714 | 100 | 13 | 3944 | 0.877 | [0.841, 0.917] | 0.982 | [0.972, 0.993] | 0.927 | -0.015 | [-0.024, -0.006] |

## 2. Warning days (daily-step runs)

An event is a distinct series and actual breach date. Warning days are the breach date minus the earliest as-of date that warned for that event. Detected events have at least one warning; missed events have none. These metrics use only daily-step runs, and the maximum possible warning days is the policy lead time (not a fixed constant across series).

| Run | Series | Cases | Method | Detected | Missed | Mean warning days | Median warning days |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Run b (daily) | 248 | 41363 | ROP | 2223 | 3 | 2.624 | 0.000 |
| Run b (daily) | 248 | 41363 | MA7 | 2214 | 12 | 2.498 | 0.000 |
| Run c (daily) | 30 | 5010 | ROP | 270 | 1 | 3.307 | 0.000 |
| Run c (daily) | 30 | 5010 | MA7 | 270 | 1 | 3.211 | 0.000 |
| Run c (daily) | 30 | 5010 | Random Forest | 270 | 1 | 3.267 | 0.000 |

## 3. Days-to-breach error and shortage error

Days-to-breach MAE uses true positives (warned and actual breach, excluding `already_below`). Shortage error over actual breaches is `sum(|predicted_shortage - actual_shortage|) / sum(actual_shortage)`; it is `n/a` if the actual-shortage denominator is zero.

| Run | Series | Cases | Method | True positives | Days-to-breach MAE | Shortage error |
| --- | --- | --- | --- | --- | --- | --- |
| Run a | 248 | 5944 | ROP | 591 | 0.701 | 0.262 |
| Run a | 248 | 5944 | MA7 | 560 | 0.863 | 0.183 |
| Run a | 248 | 5944 | Random Forest | 573 | 0.721 | 0.169 |
| Run b | 248 | 41363 | ROP | 4205 | 0.712 | 0.255 |
| Run b | 248 | 41363 | MA7 | 3999 | 0.825 | 0.188 |
| Run c | 30 | 5010 | ROP | 725 | 0.745 | 0.147 |
| Run c | 30 | 5010 | MA7 | 695 | 0.728 | 0.164 |
| Run c | 30 | 5010 | Random Forest | 714 | 0.671 | 0.138 |

## 4. Redistribution coverage (all-series runs only)

Coverage is simulated per as-of date and medicine only for runs that include every series. Donor surplus is `stock - predicted_demand - safety_stock`, using transfer-eligible active facilities only. Destinations are taken by largest predicted shortage; each gets one donor with the largest remaining surplus (facility-id tie-break as in the app), quantity `min(surplus, shortage)`, and that donor's surplus is reduced. Coverage is the share of actual shortage covered; the unsafe donor rate is the share of donor transfers where `stock - quantity - actual_demand <= safety_stock` after the donor's simulated transfers.

| Run | Series | Cases | Method | Covered actual shortage | Actual shortage | Coverage | Donor transfers | Unsafe donor transfers | Unsafe donor rate |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Run a | 248 | 5944 | ROP | 40406.16 | 43773.00 | 0.923 | 1042 | 5 | 0.005 |
| Run a | 248 | 5944 | MA7 | 38140.42 | 43773.00 | 0.871 | 889 | 12 | 0.013 |
| Run a | 248 | 5944 | Random Forest | 39322.03 | 43773.00 | 0.898 | 923 | 13 | 0.014 |
| Run b | 248 | 41363 | ROP | 291885.31 | 315715.00 | 0.925 | 7273 | 28 | 0.004 |
| Run b | 248 | 41363 | MA7 | 276175.15 | 315715.00 | 0.875 | 6320 | 99 | 0.016 |

## 5. Existing MA7 vs Random Forest forecast error

These are the existing pooled 14-day holdout metrics from the same MA7 and Random Forest forecast functions (pooled absolute error / actual consumption). They are a separate holdout evaluation, not one of the three warning backtest runs.

| Run / source | Series | Cases (observations) | Model | MAE | RMSE | WAPE |
| --- | --- | --- | --- | --- | --- | --- |
| Existing 14-day holdout | 247 | 3457 | MA7 | 2.1151 | 3.2022 | 31.64% |
| Existing 14-day holdout | 247 | 3457 | Random Forest | 1.7425 | 2.9377 | 26.07% |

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
- Raw CSV outputs are written only to temporary paths if the reference CLI commands are run and are not committed.
