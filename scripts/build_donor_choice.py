"""Build the separate Phase 20 donor-choice comparison report."""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from pathlib import Path
from uuid import UUID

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
    normalize_methods,
    run_backtest,
)
from app.services.evaluation_report import (
    DonorChoiceMetrics,
    donor_choice_comparison,
    format_metric,
)
from app.services.forecasting import analysis_transaction_filter

METHOD_LABELS = {"rop": "ROP", "ma7": "MA7", "random_forest": "Random Forest"}
POLICY_LABELS = {
    "largest_single": "Single donor",
    "nearest_up_to_3": "Plan without margin",
    "nearest_up_to_3_with_margin": "Plan with margin",
}
POLICY_ORDER = (
    "largest_single",
    "nearest_up_to_3",
    "nearest_up_to_3_with_margin",
)


def method_label(method: str) -> str:
    return METHOD_LABELS.get(method, method)


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def load_evaluation_context(
    db,
) -> tuple[
    set[UUID],
    dict[UUID, tuple[float, float] | None],
    date | None,
    date | None,
]:
    facilities = db.scalars(select(Facility)).all()
    eligible_ids = {
        facility.id
        for facility in facilities
        if facility.is_active and facility.transfer_eligible
    }
    coordinates: dict[UUID, tuple[float, float] | None] = {}
    for facility in facilities:
        if facility.latitude is not None and facility.longitude is not None:
            coordinates[facility.id] = (facility.latitude, facility.longitude)
        else:
            coordinates[facility.id] = None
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
    return eligible_ids, coordinates, first, last


def build_markdown(
    result: BacktestResult,
    comparisons: dict[str, dict[str, DonorChoiceMetrics]],
    *,
    report_date: date,
    as_of: date,
    first_consumption_date: date | None,
    last_consumption_date: date | None,
    seed_command: str,
    days: int,
    step: int,
    methods: tuple[str, ...],
    workers: int,
    runtime_seconds: float,
) -> str:
    method_text = " ".join(methods)
    lines: list[str] = []
    lines.append("# Phase 20 Donor Choice Evaluation")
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
        "- **Data statement:** **Synthetic data** — facilities and medicines are "
        "reference rows from KMHFR/KEML, while inventory, users, orders, transfers, "
        "consumption history and all results are synthetic demonstration data. "
        "Results are not evidence about real facility demand or clinical performance."
    )
    lines.append(
        "- **Separate report:** This report is separate from "
        "`docs/evaluation/results.md`; existing evaluation tables and numbers are "
        "unchanged."
    )
    lines.append("")
    lines.append("## Exact commands")
    lines.append("")
    lines.append("```sh")
    lines.append("uv sync --extra dev --extra report")
    lines.append(seed_command)
    lines.append(
        f"uv run --env-file .env python scripts/build_donor_choice.py "
        f"--out docs/evaluation/donor-choice.md --as-of {as_of.isoformat()} "
        f"--days {days} --step {step} --methods {method_text} --workers {workers}"
    )
    lines.append("```")
    lines.append("")
    lines.append("## Run")
    lines.append("")
    lines.append(
        markdown_table(
            [
                "As-of date",
                "Days",
                "Step",
                "Methods",
                "Series",
                "Cases",
                "Rows",
                "Skipped windows",
                "Runtime",
            ],
            [
                [
                    as_of.isoformat(),
                    str(days),
                    str(step),
                    ", ".join(method_label(method) for method in methods),
                    str(result.series_count),
                    str(
                        len(
                            {
                                (row.facility_id, row.medicine_id, row.as_of_date)
                                for row in result.rows
                            }
                        )
                    ),
                    str(len(result.rows)),
                    str(result.skipped_windows),
                    f"{runtime_seconds:.2f}s",
                ]
            ],
        )
    )
    lines.append("")
    lines.append("## Donor choice comparison")
    lines.append("")
    lines.append(
        "All three policies use the same simulated per-date, per-medicine donor "
        "surplus (`stock - predicted_demand - safety_stock`, transfer-eligible active "
        "facilities only), destination ordering (largest predicted shortage first), "
        "actual-shortage coverage, and unsafe-donor definition as the existing "
        "redistribution simulation. Per destination, coverage counts "
        "`min(total quantity from all donors, actual shortage)` once, so multiple "
        "donor transfers cannot count the same destination shortage more than once. "
        "**Single donor** is the existing largest single donor behavior (largest "
        "remaining surplus, facility-id tie-break). **Plan without margin** and "
        "**Plan with margin** follow the nearest, up to 3 donors policy: order donors by "
        "straight-line haversine distance with missing coordinates last, then larger "
        "remaining surplus, then facility id; take from at most three donors per "
        "destination, never exceed remaining donor surplus, and skip quantities "
        "below one unit. **Plan with margin** first reserves three days of the "
        "donor's average daily forecast demand "
        "(`3 * predicted_demand / lead_time_days`, zero when lead time is not "
        "positive), clamps the remaining plan surplus at zero, and uses that plan "
        "surplus for donor eligibility, ordering and transfer quantities."
    )
    lines.append("")
    lines.append(
        "**Batch expiry is not simulated in this comparison.** No expiry dates or "
        "batch quantities are loaded; the nearest policies are distance-only. Mean "
        "distance is the straight-line distance in kilometres across simulated donor "
        "transfers with coordinates available for both facilities; transfers with "
        "missing coordinates are excluded from that mean (and the count of transfers "
        "with distance is shown)."
    )
    lines.append("")
    table_rows: list[list[str]] = []
    for method in methods:
        for policy in POLICY_ORDER:
            metrics = comparisons[method][policy]
            table_rows.append(
                [
                    method_label(method),
                    POLICY_LABELS[policy],
                    format_metric(metrics.covered_actual_shortage, 2),
                    format_metric(metrics.actual_shortage, 2),
                    format_metric(metrics.coverage, 3),
                    str(metrics.donor_transfers),
                    str(metrics.unsafe_donor_transfers),
                    format_metric(metrics.unsafe_donor_rate, 3),
                    format_metric(metrics.mean_distance_km, 3),
                    str(metrics.distance_transfers),
                ]
            )
    lines.append(
        markdown_table(
            [
                "Method",
                "Policy",
                "Covered actual shortage",
                "Actual shortage",
                "Coverage",
                "Donor transfers",
                "Unsafe donor transfers",
                "Unsafe donor rate",
                "Mean distance (km)",
                "Transfers with distance",
            ],
            table_rows,
        )
    )
    lines.append("")
    lines.append("## Notes and limitations")
    lines.append("")
    lines.append(
        "- All operational history is synthetic demonstration data; these tables "
        "describe simulation behavior only."
    )
    lines.append(
        "- Distance is straight-line haversine distance between facility "
        "coordinates, not road distance, travel time, or transport cost."
    )
    lines.append(
        "- Batch expiry is not simulated; the comparison does not check whether "
        "expiring stock can be used in time."
    )
    lines.append(
        "- The plan policies use at most three donors per destination and are a "
        "deterministic feasible allocation, not an optimisation."
    )
    lines.append(
        "- The plan-with-margin policy reserves three days of donor forecast demand "
        "before allocating surplus; other margin values are not evaluated."
    )
    lines.append(
        "- Shortage and coverage totals add quantities across medicines and "
        "therefore mix medicine units; they are aggregate simulation indicators, "
        "not unit-normalised physical totals."
    )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("docs/evaluation/donor-choice.md"),
        help="Output markdown path (default: docs/evaluation/donor-choice.md)",
    )
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date.today(),
        help="Last day of the backtest window (default: today)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help="History window in days (default: 180)",
    )
    parser.add_argument(
        "--step",
        type=int,
        default=7,
        help="Backtest step in days (default: 7)",
    )
    parser.add_argument(
        "--methods",
        nargs="+",
        default=["rop", "ma7"],
        help="Backtest methods (default: rop ma7)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="Backtest series sample seed (default: 20260930)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Worker processes (default: 1)",
    )
    parser.add_argument(
        "--seed-command",
        default=None,
        help="Seed command recorded in the report (default: scripts/seed.py --as-of AS_OF)",
    )
    args = parser.parse_args(argv)
    if args.days < 0:
        parser.error("--days must be non-negative")
    if args.step <= 0:
        parser.error("--step must be positive")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    try:
        methods = normalize_methods(args.methods)
    except ValueError as exc:
        parser.error(str(exc))

    report_date = date.today()
    seed_command = args.seed_command or (
        "uv run --env-file .env python scripts/seed.py "
        f"--as-of {args.as_of.isoformat()}"
    )
    started = time.perf_counter()
    with SessionLocal() as db:
        eligible_ids, coordinates, first_date, last_date = load_evaluation_context(db)
        result = run_backtest(
            db,
            days=args.days,
            step=args.step,
            methods=methods,
            max_series=None,
            seed=args.seed,
            today=args.as_of,
            workers=args.workers,
        )
    runtime = time.perf_counter() - started
    comparisons = {
        method: donor_choice_comparison(
            result.rows,
            method,
            eligible_ids,
            coordinates,
        )
        for method in methods
    }
    markdown = build_markdown(
        result,
        comparisons,
        report_date=report_date,
        as_of=args.as_of,
        first_consumption_date=first_date,
        last_consumption_date=last_date,
        seed_command=seed_command,
        days=args.days,
        step=args.step,
        methods=methods,
        workers=args.workers,
        runtime_seconds=runtime,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(markdown, encoding="utf-8")
    print(f"Wrote {args.out} in {runtime:.2f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
