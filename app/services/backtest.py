from __future__ import annotations

import csv
import random
from bisect import bisect_right
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean
from typing import Callable, Iterable
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    ForecastModelCode,
    InventoryBalance,
    InventoryTransaction,
    Medicine,
)
from app.services.forecasting import (
    INCREASE_TRANSACTION_TYPES,
    _forecast_result,
    build_daily_consumption,
    build_demand_series,
)

ROP_LOOKBACK_DAYS = 90
FORECAST_LOOKBACK_DAYS = 90
DEFAULT_DAYS = 180
DEFAULT_STEP = 7
DEFAULT_SEED = 20260930
METHODS = ("rop", "ma7", "random_forest")
FORECAST_MODELS = {
    "ma7": ForecastModelCode.MOVING_AVERAGE_7D,
    "random_forest": ForecastModelCode.RANDOM_FOREST,
}
METHOD_ALIASES = {
    "moving_average_7d": "ma7",
    "moving_average": "ma7",
    "rf": "random_forest",
}
CSV_COLUMNS = (
    "facility_id",
    "facility_code",
    "medicine_id",
    "medicine_code",
    "as_of_date",
    "method",
    "lead_time_days",
    "stock",
    "safety_stock",
    "already_below",
    "warned",
    "actual_breach",
    "predicted_days_to_breach",
    "actual_days_to_breach",
    "predicted_shortage",
    "actual_shortage",
    "predicted_demand",
    "actual_demand",
)


@dataclass(frozen=True)
class BacktestRow:
    facility_id: UUID
    facility_code: str
    medicine_id: UUID
    medicine_code: str
    as_of_date: date
    method: str
    lead_time_days: int
    stock: float
    safety_stock: float
    already_below: bool
    warned: bool
    actual_breach: bool
    predicted_days_to_breach: int | None
    actual_days_to_breach: int | None
    predicted_shortage: float
    actual_shortage: float
    predicted_demand: float
    actual_demand: float


@dataclass(frozen=True)
class BacktestResult:
    rows: list[BacktestRow]
    skipped_windows: int
    skipped_censored_windows: int
    skipped_insufficient_history: int
    series_count: int
    as_of_dates: tuple[date, ...]
    methods: tuple[str, ...]


@dataclass(frozen=True)
class _SeriesSpec:
    facility_id: UUID
    facility_code: str
    medicine_id: UUID
    medicine_code: str
    safety_stock: float
    lead_time_days: int
    quantity_on_hand: Decimal


@dataclass(frozen=True)
class _CaseWork:
    as_of_date: date
    history_values: tuple[float, ...]
    history_dates: tuple[date, ...]
    lead_time_days: int
    stock: float
    safety_stock: float
    already_below: bool
    actual_breach: bool
    actual_days_to_breach: int | None
    actual_shortage: float
    actual_demand: float


def normalize_methods(methods: Iterable[str] | str) -> tuple[str, ...]:
    if isinstance(methods, str):
        raw = methods.split(",")
    else:
        raw = []
        for item in methods:
            raw.extend(item.split(","))
    normalized: list[str] = []
    for item in raw:
        name = item.strip().lower()
        if not name:
            continue
        name = METHOD_ALIASES.get(name, name)
        if name not in METHODS:
            supported = ", ".join(METHODS)
            raise ValueError(f"Unsupported backtest method {item!r}; choose from {supported}")
        if name not in normalized:
            normalized.append(name)
    if not normalized:
        raise ValueError("At least one backtest method is required")
    return tuple(normalized)


def candidate_as_of_dates(today: date, days: int, step: int) -> list[date]:
    if days < 0:
        raise ValueError("days must be non-negative")
    if step <= 0:
        raise ValueError("step must be positive")
    dates: list[date] = []
    offset = 0
    while offset <= days:
        dates.append(today - timedelta(days=offset))
        offset += step
    dates.sort()
    return dates


def _trajectory_metrics(
    stock: float,
    safety_stock: float,
    daily_demands: list[float],
) -> tuple[int | None, float]:
    days_to_breach: int | None = 0 if stock <= safety_stock else None
    minimum_stock = stock
    current = stock
    for day, demand in enumerate(daily_demands, start=1):
        current -= demand
        minimum_stock = min(minimum_stock, current)
        if days_to_breach is None and current <= safety_stock:
            days_to_breach = day
    shortage = max(0.0, safety_stock - minimum_stock)
    return days_to_breach, shortage


def _load_series_specs(db: Session) -> list[_SeriesSpec]:
    rows = db.execute(
        select(
            FacilityMedicinePolicy,
            Facility,
            Medicine,
            InventoryBalance.quantity_on_hand,
        )
        .join(Facility, Facility.id == FacilityMedicinePolicy.facility_id)
        .join(Medicine, Medicine.id == FacilityMedicinePolicy.medicine_id)
        .join(
            InventoryBalance,
            and_(
                InventoryBalance.facility_id == FacilityMedicinePolicy.facility_id,
                InventoryBalance.medicine_id == FacilityMedicinePolicy.medicine_id,
            ),
        )
        .order_by(Facility.code, Medicine.code)
    ).all()
    return [
        _SeriesSpec(
            facility_id=facility.id,
            facility_code=facility.code,
            medicine_id=medicine.id,
            medicine_code=medicine.code,
            safety_stock=float(policy.safety_stock),
            lead_time_days=int(policy.lead_time_days),
            quantity_on_hand=Decimal(balance_quantity),
        )
        for policy, facility, medicine, balance_quantity in rows
    ]


def _sample_series(
    specs: list[_SeriesSpec], max_series: int | None, seed: int
) -> list[_SeriesSpec]:
    if max_series is None:
        return list(specs)
    if max_series <= 0:
        raise ValueError("max_series must be positive")
    if max_series >= len(specs):
        return list(specs)
    sampled = random.Random(seed).sample(specs, max_series)
    sampled.sort(key=lambda item: (item.facility_code, item.medicine_code))
    return sampled


def _ledger_state(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    current_balance: Decimal,
) -> tuple[date | None, list[date], list[Decimal]]:
    rows = db.execute(
        select(
            InventoryTransaction.transaction_date,
            InventoryTransaction.transaction_type,
            InventoryTransaction.quantity,
        ).where(
            InventoryTransaction.facility_id == facility_id,
            InventoryTransaction.medicine_id == medicine_id,
        )
    ).all()
    if not rows:
        return None, [], []

    net_by_date: dict[date, Decimal] = defaultdict(Decimal)
    for transaction_date, transaction_type, quantity in rows:
        signed = (
            Decimal(quantity)
            if transaction_type in INCREASE_TRANSACTION_TYPES
            else -Decimal(quantity)
        )
        net_by_date[transaction_date] += signed

    total_net = sum(net_by_date.values(), Decimal("0"))
    running = current_balance - total_net
    dates: list[date] = []
    cumulative: list[Decimal] = []
    for transaction_date in sorted(net_by_date):
        running += net_by_date[transaction_date]
        dates.append(transaction_date)
        cumulative.append(running)
    return min(net_by_date), dates, cumulative


def _balance_after(dates: list[date], cumulative: list[Decimal], day: date) -> float:
    index = bisect_right(dates, day) - 1
    if index < 0:
        return 0.0
    return float(cumulative[index])


def _prepare_series_cases(
    db: Session,
    spec: _SeriesSpec,
    as_of_candidates: list[date],
    reference_day: date,
    selected_methods: tuple[str, ...],
    timeline_end: date,
) -> tuple[list[_CaseWork], int, int, int]:
    cases: list[_CaseWork] = []
    skipped_windows = 0
    skipped_censored = 0
    skipped_insufficient = 0
    earliest, ledger_dates, cumulative_balances = _ledger_state(
        db, spec.facility_id, spec.medicine_id, spec.quantity_on_hand
    )
    valid_dates = [
        as_of
        for as_of in as_of_candidates
        if as_of + timedelta(days=spec.lead_time_days) <= reference_day
    ]
    if earliest is not None and earliest <= timeline_end and valid_dates:
        demand_series = build_demand_series(
            db,
            spec.facility_id,
            spec.medicine_id,
            earliest,
            timeline_end,
        )
        raw_daily = dict(
            build_daily_consumption(
                db,
                spec.facility_id,
                spec.medicine_id,
                earliest,
                timeline_end,
            )
        )
    else:
        demand_series = None
        raw_daily = {}

    for as_of in valid_dates:
        if demand_series is None or earliest is None:
            skipped_windows += 1
            skipped_insufficient += 1
            continue

        history_window_start = as_of - timedelta(days=FORECAST_LOOKBACK_DAYS)
        history_end = as_of - timedelta(days=1)
        available_start = max(history_window_start, earliest)
        if history_end < earliest or available_start > history_end:
            skipped_windows += 1
            skipped_insufficient += 1
            continue
        available_count = (history_end - available_start).days + 1

        history_ok = True
        if "rop" in selected_methods and available_count < ROP_LOOKBACK_DAYS:
            history_ok = False
        if "ma7" in selected_methods and available_count < 7:
            history_ok = False
        if "random_forest" in selected_methods and available_count < 28:
            history_ok = False
        if not history_ok:
            skipped_windows += 1
            skipped_insufficient += 1
            continue

        start_index = (available_start - earliest).days
        end_index = (history_end - earliest).days
        history_values = demand_series.values[start_index : end_index + 1]
        history_dates = demand_series.dates[start_index : end_index + 1]
        if len(history_values) != available_count or not history_dates:
            skipped_windows += 1
            skipped_insufficient += 1
            continue

        if spec.lead_time_days > 0:
            truth_end = as_of + timedelta(days=spec.lead_time_days - 1)
            truth_start_index = (as_of - earliest).days
            truth_end_index = (truth_end - earliest).days
            truth_censored = demand_series.censored[
                truth_start_index : truth_end_index + 1
            ]
            if any(truth_censored):
                skipped_windows += 1
                skipped_censored += 1
                continue
            actual_demands = [
                float(raw_daily.get(as_of + timedelta(days=offset), 0.0))
                for offset in range(spec.lead_time_days)
            ]
        else:
            actual_demands = []

        stock = _balance_after(ledger_dates, cumulative_balances, as_of - timedelta(days=1))
        actual_days, actual_shortage = _trajectory_metrics(
            stock, spec.safety_stock, actual_demands
        )
        cases.append(
            _CaseWork(
                as_of_date=as_of,
                history_values=tuple(history_values),
                history_dates=tuple(history_dates),
                lead_time_days=spec.lead_time_days,
                stock=stock,
                safety_stock=spec.safety_stock,
                already_below=stock <= spec.safety_stock,
                actual_breach=actual_days is not None,
                actual_days_to_breach=actual_days,
                actual_shortage=actual_shortage,
                actual_demand=sum(actual_demands),
            )
        )
    return cases, skipped_windows, skipped_censored, skipped_insufficient


def _predict_series_cases(
    payload: tuple[tuple[str, ...], tuple[_CaseWork, ...]]
) -> list[list[tuple[str, int | None, float, float]] | None]:
    selected_methods, cases = payload
    results: list[list[tuple[str, int | None, float, float]] | None] = []
    for case in cases:
        history_values = list(case.history_values)
        history_dates = case.history_dates
        predictions: list[tuple[str, int | None, float, float]] = []
        try:
            for method in selected_methods:
                if method == "rop":
                    average = mean(history_values[-ROP_LOOKBACK_DAYS:])
                    predicted_demands = [average] * case.lead_time_days
                else:
                    forecast = _forecast_result(
                        history_values,
                        FORECAST_MODELS[method],
                        case.lead_time_days,
                        history_dates[0],
                        compute_bounds=False,
                        n_jobs=1,
                    )
                    predicted_demands = [
                        float(prediction[1]) for prediction in forecast.predictions
                    ]
                predicted_days, predicted_shortage = _trajectory_metrics(
                    case.stock, case.safety_stock, predicted_demands
                )
                predictions.append(
                    (
                        method,
                        predicted_days,
                        predicted_shortage,
                        sum(predicted_demands),
                    )
                )
        except ValueError:
            results.append(None)
        else:
            results.append(predictions)
    return results


def run_backtest(
    db: Session,
    *,
    days: int = DEFAULT_DAYS,
    step: int = DEFAULT_STEP,
    methods: Iterable[str] | str = METHODS,
    max_series: int | None = None,
    seed: int = DEFAULT_SEED,
    today: date | None = None,
    workers: int = 1,
    progress: Callable[[int, int, str, str], None] | None = None,
) -> BacktestResult:
    """Replay historical as-of dates without writing to the database.

    Every method is evaluated on the same selected cases. A series/date case is
    skipped for all methods if any selected method lacks sufficient history or
    if any day in the truth window is censored by a stockout.
    """
    selected_methods = normalize_methods(methods)
    if workers < 1:
        raise ValueError("workers must be at least 1")
    reference_day = today or date.today()
    as_of_candidates = candidate_as_of_dates(reference_day, days, step)
    specs = _sample_series(_load_series_specs(db), max_series, seed)
    timeline_end = reference_day - timedelta(days=1)

    works: list[tuple[_SeriesSpec, tuple[_CaseWork, ...]]] = []
    skipped_windows = 0
    skipped_censored_windows = 0
    skipped_insufficient_history = 0
    for spec in specs:
        cases, skipped, censored, insufficient = _prepare_series_cases(
            db,
            spec,
            as_of_candidates,
            reference_day,
            selected_methods,
            timeline_end,
        )
        skipped_windows += skipped
        skipped_censored_windows += censored
        skipped_insufficient_history += insufficient
        works.append((spec, tuple(cases)))

    payloads = [(selected_methods, cases) for _, cases in works]
    use_processes = (
        workers > 1
        and "random_forest" in selected_methods
        and len(payloads) > 1
    )
    if use_processes:
        with ProcessPoolExecutor(max_workers=workers) as executor:
            series_results = list(executor.map(_predict_series_cases, payloads))
    else:
        series_results = [_predict_series_cases(payload) for payload in payloads]

    rows: list[BacktestRow] = []
    for series_index, ((spec, cases), case_results) in enumerate(
        zip(works, series_results), start=1
    ):
        for case, predictions in zip(cases, case_results):
            if predictions is None:
                skipped_windows += 1
                skipped_insufficient_history += 1
                continue
            for method, predicted_days, predicted_shortage, predicted_demand in predictions:
                rows.append(
                    BacktestRow(
                        facility_id=spec.facility_id,
                        facility_code=spec.facility_code,
                        medicine_id=spec.medicine_id,
                        medicine_code=spec.medicine_code,
                        as_of_date=case.as_of_date,
                        method=method,
                        lead_time_days=case.lead_time_days,
                        stock=case.stock,
                        safety_stock=case.safety_stock,
                        already_below=case.already_below,
                        warned=predicted_days is not None,
                        actual_breach=case.actual_breach,
                        predicted_days_to_breach=predicted_days,
                        actual_days_to_breach=case.actual_days_to_breach,
                        predicted_shortage=predicted_shortage,
                        actual_shortage=case.actual_shortage,
                        predicted_demand=predicted_demand,
                        actual_demand=case.actual_demand,
                    )
                )
        if progress is not None:
            progress(series_index, len(specs), spec.facility_code, spec.medicine_code)

    return BacktestResult(
        rows=rows,
        skipped_windows=skipped_windows,
        skipped_censored_windows=skipped_censored_windows,
        skipped_insufficient_history=skipped_insufficient_history,
        series_count=len(specs),
        as_of_dates=tuple(as_of_candidates),
        methods=selected_methods,
    )


def write_csv(result: BacktestResult, path: str | Path) -> int:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for row in result.rows:
            writer.writerow(
                {
                    "facility_id": str(row.facility_id),
                    "facility_code": row.facility_code,
                    "medicine_id": str(row.medicine_id),
                    "medicine_code": row.medicine_code,
                    "as_of_date": row.as_of_date.isoformat(),
                    "method": row.method,
                    "lead_time_days": row.lead_time_days,
                    "stock": round(row.stock, 6),
                    "safety_stock": round(row.safety_stock, 6),
                    "already_below": row.already_below,
                    "warned": row.warned,
                    "actual_breach": row.actual_breach,
                    "predicted_days_to_breach": (
                        "" if row.predicted_days_to_breach is None else row.predicted_days_to_breach
                    ),
                    "actual_days_to_breach": (
                        "" if row.actual_days_to_breach is None else row.actual_days_to_breach
                    ),
                    "predicted_shortage": round(row.predicted_shortage, 6),
                    "actual_shortage": round(row.actual_shortage, 6),
                    "predicted_demand": round(row.predicted_demand, 6),
                    "actual_demand": round(row.actual_demand, 6),
                }
            )
    return len(result.rows)
