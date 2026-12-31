"""Run the read-only reorder-point vs forecast warning backtest and write CSV."""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal
from app.services.backtest import (
    DEFAULT_DAYS,
    DEFAULT_SEED,
    DEFAULT_STEP,
    METHODS,
    normalize_methods,
    run_backtest,
    write_csv,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help="History window in days (default: 180)",
    )
    parser.add_argument(
        "--step",
        type=int,
        default=DEFAULT_STEP,
        help="Days between as-of dates (default: 7)",
    )
    parser.add_argument(
        "--methods",
        nargs="+",
        default=list(METHODS),
        help="Methods: rop, ma7, random_forest (comma-separated or space-separated)",
    )
    parser.add_argument(
        "--max-series",
        type=int,
        default=None,
        help="Optional seeded random sample size of facility-medicine series",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="Random seed used with --max-series",
    )
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date.today(),
        help="Last day of the backtest (default: today)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("/tmp/medstock-backtest.csv"),
        help="CSV output path (default: /tmp/medstock-backtest.csv)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, os.cpu_count() or 1),
        help="Parallel worker processes for Random Forest forecasts (default: up to 8)",
    )
    args = parser.parse_args(argv)
    try:
        methods = normalize_methods(args.methods)
        if args.max_series is not None and args.max_series <= 0:
            raise ValueError("--max-series must be positive")
        if args.days < 0:
            raise ValueError("--days must be non-negative")
        if args.step <= 0:
            raise ValueError("--step must be positive")
        if args.workers < 1:
            raise ValueError("--workers must be at least 1")
    except ValueError as exc:
        parser.error(str(exc))

    started = time.perf_counter()
    print(
        f"Starting backtest: as_of={args.as_of}, days={args.days}, step={args.step}, "
        f"methods={','.join(methods)}, max_series={args.max_series}, seed={args.seed}, "
        f"workers={args.workers}",
        flush=True,
    )

    def progress(index: int, total: int, facility_code: str, medicine_code: str) -> None:
        print(
            f"[{index}/{total}] {facility_code} / {medicine_code}",
            flush=True,
        )

    with SessionLocal() as db:
        result = run_backtest(
            db,
            days=args.days,
            step=args.step,
            methods=methods,
            max_series=args.max_series,
            seed=args.seed,
            today=args.as_of,
            workers=args.workers,
            progress=progress,
        )

    rows_written = write_csv(result, args.out)
    elapsed = time.perf_counter() - started
    print(f"Wrote {rows_written} rows to {args.out}", flush=True)
    print(
        f"Selected series: {result.series_count}; skipped windows: "
        f"{result.skipped_windows} (censored={result.skipped_censored_windows}, "
        f"insufficient_history={result.skipped_insufficient_history})",
        flush=True,
    )
    print(f"Runtime: {elapsed:.2f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
