"""Build the Phase 14 evaluation report and charts from read-only backtest runs."""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.core import (
    Facility,
    InventoryTransaction,
    InventoryTransactionType,
)
from app.services.backtest import (
    DEFAULT_DAYS,
    DEFAULT_SEED,
    BacktestResult,
    run_backtest,
)
from app.services.evaluation_report import (
    DEFAULT_BOOTSTRAP_ROUNDS,
    DEFAULT_BOOTSTRAP_SEED,
    BootstrapInterval,
    ConfusionMetrics,
    RedistributionMetrics,
    WarningDaysMetrics,
    bootstrap_intervals,
    confusion_metrics,
    days_to_breach_mae,
    forecast_error_metrics,
    format_metric,
    redistribution_coverage,
    shortage_error,
    warning_days_metrics,
)
from app.services.forecasting import analysis_transaction_filter

MODEL_LABELS = {
    "rop": "ROP",
    "ma7": "MA7",
    "random_forest": "Random Forest",
    "MOVING_AVERAGE_7D": "MA7",
    "RANDOM_FOREST": "Random Forest",
}
METHOD_ORDER = ("rop", "ma7", "random_forest")


@dataclass
class RunSummary:
    key: str
    description: str
    methods: tuple[str, ...]
    step: int
    all_series: bool
    result: BacktestResult
    case_count: int
    runtime_seconds: float
    confusion: dict[str, ConfusionMetrics]
    bootstrap: dict[str, BootstrapInterval]
    warning_days: dict[str, WarningDaysMetrics]
    days_mae: dict[str, float | None]
    shortage_error: dict[str, float | None]
    redistribution: dict[str, RedistributionMetrics] | None


def method_label(method: str) -> str:
    return MODEL_LABELS.get(method, method)


def format_interval(interval: tuple[float | None, float | None], digits: int = 3) -> str:
    low, high = interval
    if low is None or high is None:
        return "n/a"
    return f"[{low:.{digits}f}, {high:.{digits}f}]"


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def consumption_date_range(db) -> tuple[date | None, date | None]:
    first, last = db.execute(
        select(
            func.min(InventoryTransaction.transaction_date),
            func.max(InventoryTransaction.transaction_date),
        ).where(
            InventoryTransaction.transaction_type
            == InventoryTransactionType.CONSUMPTION,
            analysis_transaction_filter(),
        )
    ).one()
    return first, last


def case_count(result: BacktestResult) -> int:
    return len(
        {
            (row.facility_id, row.medicine_id, row.as_of_date)
            for row in result.rows
        }
    )


def summarize_run(
    key: str,
    description: str,
    methods: tuple[str, ...],
    step: int,
    all_series: bool,
    result: BacktestResult,
    runtime_seconds: float,
    eligible_ids: set,
    bootstrap_rounds: int,
    bootstrap_seed: int,
) -> RunSummary:
    return RunSummary(
        key=key,
        description=description,
        methods=methods,
        step=step,
        all_series=all_series,
        result=result,
        case_count=case_count(result),
        runtime_seconds=runtime_seconds,
        confusion={method: confusion_metrics(result.rows, method) for method in methods},
        bootstrap=bootstrap_intervals(
            result.rows,
            methods,
            rounds=bootstrap_rounds,
            seed=bootstrap_seed,
        ),
        warning_days={
            method: warning_days_metrics(result.rows, method) for method in methods
        },
        days_mae={method: days_to_breach_mae(result.rows, method) for method in methods},
        shortage_error={
            method: shortage_error(result.rows, method) for method in methods
        },
        redistribution=(
            {
                method: redistribution_coverage(result.rows, method, eligible_ids)
                for method in methods
            }
            if all_series
            else None
        ),
    )


def _annotate_bar(ax, x: float, value: float | None, interval=None) -> None:
    if value is None:
        ax.text(x, 0.02, "n/a", ha="center", va="bottom", fontsize=7, rotation=90)
        return
    label = f"{value:.2f}"
    if interval is not None:
        label += f"\n[{interval[0]:.2f}, {interval[1]:.2f}]"
    top = max(value, interval[1] if interval is not None else value)
    ax.text(x, min(top + 0.03, 1.12), label, ha="center", va="bottom", fontsize=7)


def build_charts(
    runs: list[RunSummary],
    out_dir: Path,
    forecast_metrics: list[dict],
) -> list[tuple[str, str]]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    chart_files: list[tuple[str, str]] = []

    # 1. Precision and recall with 95% bootstrap intervals, one panel per run.
    fig, axes = plt.subplots(1, len(runs), figsize=(5 * len(runs), 4.5), squeeze=False)
    width = 0.35
    for ax, run in zip(axes[0], runs):
        xs = list(range(len(run.methods)))
        for offset, metric_name, color, legend in (
            (-width / 2, "precision", "#2563eb", "Precision"),
            (width / 2, "recall", "#ea580c", "Recall"),
        ):
            values, lower_errors, upper_errors = [], [], []
            for method in run.methods:
                value = getattr(run.confusion[method], metric_name)
                interval = getattr(run.bootstrap[method], metric_name)
                values.append(float("nan") if value is None else value)
                if value is not None and interval[0] is not None and interval[1] is not None:
                    lower_errors.append(value - interval[0])
                    upper_errors.append(interval[1] - value)
                else:
                    lower_errors.append(0.0)
                    upper_errors.append(0.0)
            positions = [x + offset for x in xs]
            ax.bar(
                positions,
                values,
                width,
                label=legend,
                color=color,
                yerr=[lower_errors, upper_errors],
                capsize=3,
            )
            for x, method in zip(positions, run.methods):
                value = getattr(run.confusion[method], metric_name)
                interval = getattr(run.bootstrap[method], metric_name)
                if value is None or interval[0] is None or interval[1] is None:
                    _annotate_bar(ax, x, value)
                else:
                    _annotate_bar(ax, x, value, interval)
        ax.set_xticks(xs, [method_label(method) for method in run.methods])
        ax.set_ylim(0, 1.35)
        ax.set_ylabel("Score")
        ax.set_title(
            f"Run {run.key}: step {run.step}\n"
            f"series {run.result.series_count}, cases {run.case_count}",
            fontsize=9,
        )
        ax.legend(fontsize=8, loc="upper right")
        ax.grid(axis="y", alpha=0.25)
    fig.suptitle(
        "Warning precision and recall with 95% series-bootstrap intervals"
    )
    fig.tight_layout()
    path = out_dir / "precision_recall.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    chart_files.append(
        (
            "precision_recall.png",
            "Warning precision and recall with 95% series-bootstrap intervals.",
        )
    )

    # 2. Warning days for daily-step runs.
    daily_runs = [run for run in runs if run.step == 1]
    fig, axes = plt.subplots(
        1, len(daily_runs), figsize=(5 * len(daily_runs), 4.5), squeeze=False
    )
    for ax, run in zip(axes[0], daily_runs):
        xs = list(range(len(run.methods)))
        for offset, metric_name, color, legend in (
            (-width / 2, "mean_days", "#0f766e", "Mean warning days"),
            (width / 2, "median_days", "#7c3aed", "Median warning days"),
        ):
            values = [
                float("nan")
                if getattr(run.warning_days[method], metric_name) is None
                else getattr(run.warning_days[method], metric_name)
                for method in run.methods
            ]
            positions = [x + offset for x in xs]
            ax.bar(positions, values, width, label=legend, color=color)
            for x, method in zip(positions, run.methods):
                value = getattr(run.warning_days[method], metric_name)
                _annotate_bar(ax, x, value)
        ax.set_xticks(xs, [method_label(method) for method in run.methods])
        max_mean = max(
            (
                run.warning_days[method].mean_days or 0.0
                for method in run.methods
            ),
            default=0.0,
        )
        ax.set_ylim(0, max(1.0, max_mean * 1.35))
        ax.set_ylabel("Days")
        ax.set_title(
            f"Run {run.key}: step 1 (daily), series {run.result.series_count}, "
            f"cases {run.case_count}\nMaximum possible warning days = lead time",
            fontsize=9,
        )
        ax.legend(fontsize=8)
        ax.grid(axis="y", alpha=0.25)
    fig.suptitle("Warning days by detected breach event (daily-step runs)")
    fig.tight_layout()
    path = out_dir / "warning_days.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    chart_files.append(
        (
            "warning_days.png",
            "Mean and median warning days by event for daily-step runs.",
        )
    )

    # 3. Shortage error by run.
    fig, ax = plt.subplots(figsize=(9, 4.5))
    cluster_width = 0.8
    for run_index, run in enumerate(runs):
        method_count = len(run.methods)
        bar_width = cluster_width / max(method_count, 1)
        center = run_index * 1.6
        colors = {"rop": "#64748b", "ma7": "#2563eb", "random_forest": "#16a34a"}
        for method_index, method in enumerate(run.methods):
            x = center + (method_index - (method_count - 1) / 2) * bar_width
            value = run.shortage_error[method]
            ax.bar(
                x,
                float("nan") if value is None else value,
                bar_width * 0.9,
                color=colors.get(method, "#64748b"),
                label=method_label(method) if run_index == 0 else None,
            )
            if value is None:
                ax.text(x, 0.01, "n/a", ha="center", va="bottom", fontsize=7)
            else:
                ax.text(x, value * 1.02, f"{value:.2f}", ha="center", va="bottom", fontsize=7)
    ax.set_xticks(
        [run_index * 1.6 for run_index in range(len(runs))],
        [
            f"Run {run.key}\nseries {run.result.series_count}, cases {run.case_count}"
            for run in runs
        ],
    )
    ax.set_ylabel("Shortage error = sum |predicted - actual| / sum actual")
    ax.set_title("Shortage error over actual breach cases")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(fontsize=8)
    fig.tight_layout()
    path = out_dir / "shortage_error.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    chart_files.append(
        (
            "shortage_error.png",
            "Shortage error over actual breaches by run and method.",
        )
    )

    # 4. Redistribution coverage and unsafe donor rate for all-series runs.
    all_series_runs = [run for run in runs if run.all_series and run.redistribution]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5))
    for ax, metric_name, title in (
        (axes[0], "coverage", "Actual shortage covered"),
        (axes[1], "unsafe_donor_rate", "Unsafe donor transfer rate"),
    ):
        xs, labels, values = [], [], []
        for run in all_series_runs:
            for method in run.methods:
                xs.append(len(xs))
                labels.append(
                    f"{method_label(method)}\nRun {run.key} "
                    f"({run.result.series_count}/{run.case_count})"
                )
                value = getattr(run.redistribution[method], metric_name)
                values.append(float("nan") if value is None else value)
        ax.bar(xs, values, color="#0369a1")
        for x, value, run, method in zip(
            xs,
            values,
            [
                run
                for run in all_series_runs
                for _ in run.methods
            ],
            [
                method
                for run in all_series_runs
                for method in run.methods
            ],
        ):
            raw_value = getattr(run.redistribution[method], metric_name)
            if raw_value is None:
                ax.text(x, 0.01, "n/a", ha="center", va="bottom", fontsize=7)
            else:
                ax.text(x, raw_value * 1.02, f"{raw_value:.2f}", ha="center", va="bottom", fontsize=7)
        ax.set_xticks(xs, labels, fontsize=7)
        ax.set_ylim(0, 1.25)
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.25)
    fig.suptitle(
        "Redistribution coverage (all-series runs only; series/cases below each label)"
    )
    fig.tight_layout()
    path = out_dir / "redistribution_coverage.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    chart_files.append(
        (
            "redistribution_coverage.png",
            "Simulated redistribution coverage and unsafe donor rate for all-series runs.",
        )
    )
    return chart_files


def build_markdown(
    runs: list[RunSummary],
    forecast_metrics: list[dict],
    *,
    report_date: date,
    as_of: date,
    first_consumption_date: date | None,
    last_consumption_date: date | None,
    seed_command: str,
    days: int,
    sample_size: int,
    seed: int,
    bootstrap_rounds: int,
    bootstrap_seed: int,
    workers: int,
    chart_files: list[tuple[str, str]],
) -> str:
    lines: list[str] = []
    lines.append("# Phase 14 Evaluation Results")
    lines.append("")
    lines.append(f"- **Date:** {report_date.isoformat()}")
    lines.append(f"- **As-of date:** {as_of.isoformat()}")
    lines.append(
        "- **First consumption date:** "
        f"{first_consumption_date.isoformat() if first_consumption_date else 'n/a'}"
    )
    lines.append(
        "- **Last consumption date:** "
        f"{last_consumption_date.isoformat() if last_consumption_date else 'n/a'}"
    )
    lines.append(f"- **Seed command:** `{seed_command}`")
    lines.append(
        f"- **Seeds:** series sample seed `{seed}`; bootstrap seed `{bootstrap_seed}` "
        f"({bootstrap_rounds} rounds)"
    )
    lines.append(
        "- **Data statement:** **Synthetic data** — facilities and medicines are "
        "reference rows from KMHFR/KEML, while inventory, users, orders, transfers, "
        "consumption history and all results are synthetic demonstration data. "
        "Results are not evidence about real facility demand or clinical performance."
    )
    lines.append(
        "- **Standing:** Methods, thresholds, seeds and definitions were not tuned "
        "to improve results. Methods are only compared within the same run."
    )
    lines.append("")
    lines.append("## Exact commands")
    lines.append("")
    lines.append("```sh")
    lines.append("uv sync --extra dev --extra report")
    lines.append(seed_command)
    lines.append(
        f"uv run --env-file .env python scripts/build_evaluation.py "
        f"--out-dir docs/evaluation --as-of {as_of.isoformat()} --days {days} "
        f"--sample-size {sample_size} --seed {seed} "
        f"--bootstrap-seed {bootstrap_seed} --rounds {bootstrap_rounds} "
        f"--workers {workers}"
    )
    lines.append("```")
    lines.append("")
    lines.append(
        "The report builder runs the following read-only backtest runs directly "
        "(equivalent CSV commands are shown for reference; raw CSVs are not "
        "committed):"
    )
    lines.append("")
    lines.append("```sh")
    lines.append(
        f"# Run a: all series, step 7, all three methods\n"
        f"uv run --env-file .env python scripts/run_backtest.py "
        f"--as-of {as_of.isoformat()} --days {days} "
        f"--step 7 --methods rop ma7 random_forest --out /tmp/medstock-run-a.csv"
    )
    lines.append(
        f"# Run b: all series, step 1, rop and ma7\n"
        f"uv run --env-file .env python scripts/run_backtest.py "
        f"--as-of {as_of.isoformat()} --days {days} "
        f"--step 1 --methods rop ma7 --out /tmp/medstock-run-b.csv"
    )
    lines.append(
        f"# Run c: seeded {sample_size}-series sample, step 1, all three methods\n"
        f"uv run --env-file .env python scripts/run_backtest.py "
        f"--as-of {as_of.isoformat()} --days {days} "
        f"--step 1 --methods rop ma7 random_forest --max-series {sample_size} "
        f"--seed {seed} --out /tmp/medstock-run-c.csv"
    )
    lines.append("```")
    lines.append("")
    lines.append("## Runs")
    lines.append("")
    run_rows = []
    for run in runs:
        run_rows.append(
            [
                f"Run {run.key}",
                run.description,
                str(run.step),
                ", ".join(method_label(method) for method in run.methods),
                str(run.result.series_count),
                str(run.case_count),
                str(run.result.skipped_windows),
                f"{run.runtime_seconds:.2f}s",
            ]
        )
    lines.append(
        markdown_table(
            [
                "Run",
                "Definition",
                "Step",
                "Methods",
                "Series",
                "Cases",
                "Skipped windows",
                "Runtime",
            ],
            run_rows,
        )
    )
    lines.append("")
    lines.append(
        "A case is one facility-medicine series and as-of date. Every selected "
        "method is evaluated on the same cases within a run."
    )
    lines.append("")

    lines.append("## 1. Warning classification and 95% intervals")
    lines.append("")
    lines.append(
        "Warnings exclude `already_below` cases. Precision is `TP / (TP + FP)`, "
        "recall is `TP / (TP + FN)`, and F1 is the harmonic mean of precision and "
        "recall; undefined ratios are `n/a`. Intervals are percentile 95% bootstrap "
        f"intervals from {bootstrap_rounds} rounds resampling whole facility-medicine "
        f"series with replacement (shared resamples across methods, seed "
        f"`{bootstrap_seed}`). Recall differences are each method minus ROP within "
        "the same run."
    )
    lines.append("")
    classification_rows = []
    for run in runs:
        for method in run.methods:
            confusion = run.confusion[method]
            interval = run.bootstrap[method]
            classification_rows.append(
                [
                    f"Run {run.key}",
                    str(run.result.series_count),
                    str(run.case_count),
                    method_label(method),
                    str(confusion.tp),
                    str(confusion.fp),
                    str(confusion.fn),
                    str(confusion.tn),
                    format_metric(confusion.precision, 3),
                    format_interval(interval.precision),
                    format_metric(confusion.recall, 3),
                    format_interval(interval.recall),
                    format_metric(confusion.f1, 3),
                    format_metric(
                        None
                        if confusion.recall is None
                        or run.confusion["rop"].recall is None
                        else confusion.recall - run.confusion["rop"].recall,
                        3,
                    ),
                    format_interval(interval.recall_diff_vs_rop),
                ]
            )
    lines.append(
        markdown_table(
            [
                "Run",
                "Series",
                "Cases",
                "Method",
                "TP",
                "FP",
                "FN",
                "TN",
                "Precision",
                "Precision 95% CI",
                "Recall",
                "Recall 95% CI",
                "F1",
                "Recall - ROP",
                "Recall diff 95% CI",
            ],
            classification_rows,
        )
    )
    lines.append("")

    lines.append("## 2. Warning days (daily-step runs)")
    lines.append("")
    lines.append(
        "An event is a distinct series and actual breach date. Warning days are the "
        "breach date minus the earliest as-of date that warned for that event. "
        "Detected events have at least one warning; missed events have none. These "
        "metrics use only daily-step runs, and the maximum possible warning days is "
        "the policy lead time (not a fixed constant across series)."
    )
    lines.append("")
    warning_rows = []
    for run in runs:
        if run.step != 1:
            continue
        for method in run.methods:
            metrics = run.warning_days[method]
            warning_rows.append(
                [
                    f"Run {run.key} (daily)",
                    str(run.result.series_count),
                    str(run.case_count),
                    method_label(method),
                    str(metrics.detected),
                    str(metrics.missed),
                    format_metric(metrics.mean_days, 3),
                    format_metric(metrics.median_days, 3),
                ]
            )
    lines.append(
        markdown_table(
            [
                "Run",
                "Series",
                "Cases",
                "Method",
                "Detected",
                "Missed",
                "Mean warning days",
                "Median warning days",
            ],
            warning_rows,
        )
    )
    lines.append("")

    lines.append("## 3. Days-to-breach error and shortage error")
    lines.append("")
    lines.append(
        "Days-to-breach MAE uses true positives (warned and actual breach, excluding "
        "`already_below`). Shortage error over actual breaches is "
        "`sum(|predicted_shortage - actual_shortage|) / sum(actual_shortage)`; it is "
        "`n/a` if the actual-shortage denominator is zero."
    )
    lines.append("")
    error_rows = []
    for run in runs:
        for method in run.methods:
            error_rows.append(
                [
                    f"Run {run.key}",
                    str(run.result.series_count),
                    str(run.case_count),
                    method_label(method),
                    str(run.confusion[method].tp),
                    format_metric(run.days_mae[method], 3),
                    format_metric(run.shortage_error[method], 3),
                ]
            )
    lines.append(
        markdown_table(
            [
                "Run",
                "Series",
                "Cases",
                "Method",
                "True positives",
                "Days-to-breach MAE",
                "Shortage error",
            ],
            error_rows,
        )
    )
    lines.append("")

    lines.append("## 4. Redistribution coverage (all-series runs only)")
    lines.append("")
    lines.append(
        "Coverage is simulated per as-of date and medicine only for runs that "
        "include every series. Donor surplus is `stock - predicted_demand - "
        "safety_stock`, using transfer-eligible active facilities only. "
        "Destinations are taken by largest predicted shortage; each gets one donor "
        "with the largest remaining surplus (facility-id tie-break as in the app), "
        "quantity `min(surplus, shortage)`, and that donor's surplus is reduced. "
        "Coverage is the share of actual shortage covered; the unsafe donor rate is "
        "the share of donor transfers where `stock - quantity - actual_demand <= "
        "safety_stock` after the donor's simulated transfers."
    )
    lines.append("")
    redistribution_rows = []
    for run in runs:
        if not run.all_series or run.redistribution is None:
            continue
        for method in run.methods:
            metrics = run.redistribution[method]
            redistribution_rows.append(
                [
                    f"Run {run.key}",
                    str(run.result.series_count),
                    str(run.case_count),
                    method_label(method),
                    format_metric(metrics.covered_actual_shortage, 2),
                    format_metric(metrics.actual_shortage, 2),
                    format_metric(metrics.coverage, 3),
                    str(metrics.donor_transfers),
                    str(metrics.unsafe_donor_transfers),
                    format_metric(metrics.unsafe_donor_rate, 3),
                ]
            )
    lines.append(
        markdown_table(
            [
                "Run",
                "Series",
                "Cases",
                "Method",
                "Covered actual shortage",
                "Actual shortage",
                "Coverage",
                "Donor transfers",
                "Unsafe donor transfers",
                "Unsafe donor rate",
            ],
            redistribution_rows,
        )
    )
    lines.append("")

    lines.append("## 5. Existing MA7 vs Random Forest forecast error")
    lines.append("")
    lines.append(
        "These are the existing pooled 14-day holdout metrics from the same MA7 and "
        "Random Forest forecast functions (pooled absolute error / actual "
        "consumption). They are a separate holdout evaluation, not one of the three "
        "warning backtest runs."
    )
    lines.append("")
    forecast_rows = []
    for item in forecast_metrics:
        forecast_rows.append(
            [
                "Existing 14-day holdout",
                str(item["evaluated_series"]),
                str(item["observations"]),
                MODEL_LABELS.get(item["model"], item["model"]),
                format_metric(item["mae"], 4),
                format_metric(item["rmse"], 4),
                (
                    "n/a"
                    if item["wape"] is None
                    else f"{item['wape']:.2f}%"
                ),
            ]
        )
    lines.append(
        markdown_table(
            [
                "Run / source",
                "Series",
                "Cases (observations)",
                "Model",
                "MAE",
                "RMSE",
                "WAPE",
            ],
            forecast_rows,
        )
    )
    lines.append("")

    lines.append("## Charts")
    lines.append("")
    for filename, caption in chart_files:
        lines.append(f"![{caption}]({filename})")
        lines.append("")
        lines.append(f"*{caption}*")
        lines.append("")
    lines.append("## Notes and limitations")
    lines.append("")
    lines.append(
        "- All operational history is synthetic demonstration data; these tables "
        "describe simulation behavior only."
    )
    lines.append(
        "- The warning backtest excludes deliveries, receipts, purchase orders and "
        "transfers from both predictions and truth, and skips censored stockout "
        "truth windows and insufficient-history cases."
    )
    lines.append(
        "- Bootstrap intervals resample whole facility-medicine series; undefined "
        "resample metrics are omitted from percentile calculation, and if a metric "
        "is never defined it is reported as `n/a`."
    )
    lines.append(
        "- Redistribution coverage is a deterministic simulated allocation, not an "
        "executed transfer or an optimisation, and is only computed for all-series "
        "runs."
    )
    lines.append(
        "- Shortage and coverage totals add quantities across medicines and therefore "
        "mix medicine units; they are aggregate simulation indicators, not "
        "unit-normalised physical totals."
    )
    lines.append(
        "- Raw CSV outputs are written only to temporary paths if the reference CLI "
        "commands are run and are not committed."
    )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("docs/evaluation"),
        help="Directory for results.md and PNG charts (default: docs/evaluation)",
    )
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date.today(),
        help="Last day of the backtest and forecast error window (default: today)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help="History window in days (default: 180)",
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=30,
        help="Seeded sample size for run c (default: 30)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="Seed for run c sample selection (default: 20260930)",
    )
    parser.add_argument(
        "--bootstrap-seed",
        type=int,
        default=DEFAULT_BOOTSTRAP_SEED,
        help="Seed for bootstrap resampling (default: 20260930)",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=DEFAULT_BOOTSTRAP_ROUNDS,
        help="Bootstrap rounds (default: 1000)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, os.cpu_count() or 1),
        help="Parallel worker processes for Random Forest forecasts (default: up to 8)",
    )
    parser.add_argument(
        "--seed-command",
        default=None,
        help="Seed command recorded in results.md (default: scripts/seed.py --as-of AS_OF)",
    )
    args = parser.parse_args(argv)
    if args.days < 0:
        parser.error("--days must be non-negative")
    if args.sample_size <= 0:
        parser.error("--sample-size must be positive")
    if args.rounds <= 0:
        parser.error("--rounds must be positive")
    if args.workers < 1:
        parser.error("--workers must be at least 1")

    report_date = date.today()
    seed_command = args.seed_command or (
        "uv run --env-file .env python scripts/seed.py "
        f"--as-of {args.as_of.isoformat()}"
    )
    started_all = time.perf_counter()
    run_specs = [
        (
            "a",
            "All series, step 7, all three methods",
            7,
            ("rop", "ma7", "random_forest"),
            None,
            True,
        ),
        (
            "b",
            "All series, step 1, ROP and MA7",
            1,
            ("rop", "ma7"),
            None,
            True,
        ),
        (
            "c",
            f"Seeded {args.sample_size}-series sample, step 1, all three methods",
            1,
            ("rop", "ma7", "random_forest"),
            args.sample_size,
            False,
        ),
    ]
    summaries: list[RunSummary] = []
    forecast_metrics: list[dict] = []
    with SessionLocal() as db:
        first_consumption_date, last_consumption_date = consumption_date_range(db)
        eligible_ids = set(
            db.scalars(
                select(Facility.id).where(
                    Facility.is_active.is_(True),
                    Facility.transfer_eligible.is_(True),
                )
            ).all()
        )
        print("Computing existing MA7 vs Random Forest forecast error...", flush=True)
        forecast_started = time.perf_counter()
        forecast_metrics = forecast_error_metrics(
            db, end=args.as_of, workers=args.workers
        )
        print(
            f"Forecast error evaluation finished in "
            f"{time.perf_counter() - forecast_started:.2f}s",
            flush=True,
        )
        for key, description, step, methods, max_series, all_series in run_specs:
            started = time.perf_counter()
            print(
                f"Starting run {key}: {description}, as_of={args.as_of}, "
                f"days={args.days}, step={step}, methods={','.join(methods)}, "
                f"max_series={max_series}, seed={args.seed}",
                flush=True,
            )

            def progress(
                index: int,
                total: int,
                facility_code: str,
                medicine_code: str,
                *,
                run_key: str = key,
            ) -> None:
                print(
                    f"[run {run_key} {index}/{total}] "
                    f"{facility_code} / {medicine_code}",
                    flush=True,
                )

            result = run_backtest(
                db,
                days=args.days,
                step=step,
                methods=methods,
                max_series=max_series,
                seed=args.seed,
                today=args.as_of,
                workers=args.workers,
                progress=progress,
            )
            runtime = time.perf_counter() - started
            summary = summarize_run(
                key,
                description,
                methods,
                step,
                all_series,
                result,
                runtime,
                eligible_ids,
                args.rounds,
                args.bootstrap_seed,
            )
            summaries.append(summary)
            print(
                f"Finished run {key} in {runtime:.2f}s: "
                f"series={result.series_count}, cases={summary.case_count}, "
                f"rows={len(result.rows)}, skipped={result.skipped_windows}",
                flush=True,
            )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    print("Building charts...", flush=True)
    chart_files = build_charts(summaries, args.out_dir, forecast_metrics)
    markdown = build_markdown(
        summaries,
        forecast_metrics,
        report_date=report_date,
        as_of=args.as_of,
        first_consumption_date=first_consumption_date,
        last_consumption_date=last_consumption_date,
        seed_command=seed_command,
        days=args.days,
        sample_size=args.sample_size,
        seed=args.seed,
        bootstrap_rounds=args.rounds,
        bootstrap_seed=args.bootstrap_seed,
        workers=args.workers,
        chart_files=chart_files,
    )
    (args.out_dir / "results.md").write_text(markdown, encoding="utf-8")
    total_runtime = time.perf_counter() - started_all
    print(f"Wrote {args.out_dir / 'results.md'} and {len(chart_files)} charts", flush=True)
    print(f"Total runtime: {total_runtime:.2f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
