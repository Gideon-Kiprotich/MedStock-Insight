"""Read-only summary metrics for the Phase 13 backtest and existing forecast evaluation."""

from __future__ import annotations

import random
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from math import floor
from statistics import median
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.core import (
    Facility,
    ForecastModelCode,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
)
from app.services.analytics import aggregate_rows
from app.services.backtest import BacktestRow
from app.services.forecasting import (
    analysis_transaction_filter,
    build_demand_series,
    evaluate_series,
)
from app.services.geo import facility_distance_km
from app.services.redistribution import PLAN_DONOR_MARGIN_DAYS

DEFAULT_BOOTSTRAP_ROUNDS = 1000
DEFAULT_BOOTSTRAP_SEED = 20260930


@dataclass(frozen=True)
class ConfusionMetrics:
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float | None
    recall: float | None
    f1: float | None


@dataclass(frozen=True)
class WarningDaysMetrics:
    detected: int
    missed: int
    mean_days: float | None
    median_days: float | None


@dataclass(frozen=True)
class BootstrapInterval:
    precision: tuple[float | None, float | None]
    recall: tuple[float | None, float | None]
    recall_diff_vs_rop: tuple[float | None, float | None]


@dataclass(frozen=True)
class RedistributionMetrics:
    covered_actual_shortage: float
    actual_shortage: float
    coverage: float | None
    donor_transfers: int
    unsafe_donor_transfers: int
    unsafe_donor_rate: float | None


@dataclass(frozen=True)
class DonorChoiceMetrics:
    covered_actual_shortage: float
    actual_shortage: float
    coverage: float | None
    donor_transfers: int
    unsafe_donor_transfers: int
    unsafe_donor_rate: float | None
    mean_distance_km: float | None
    distance_transfers: int


DONOR_CHOICE_POLICIES = (
    "largest_single",
    "nearest_up_to_3",
    "nearest_up_to_3_with_margin",
)


def format_metric(value: float | None, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def _ratio(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def confusion_metrics(rows: list[BacktestRow], method: str) -> ConfusionMetrics:
    tp = fp = fn = tn = 0
    for row in rows:
        if row.method != method or row.already_below:
            continue
        if row.warned and row.actual_breach:
            tp += 1
        elif row.warned and not row.actual_breach:
            fp += 1
        elif not row.warned and row.actual_breach:
            fn += 1
        else:
            tn += 1
    precision = _ratio(tp, tp + fp)
    recall = _ratio(tp, tp + fn)
    if precision is None or recall is None or precision + recall == 0:
        f1 = None
    else:
        f1 = 2 * precision * recall / (precision + recall)
    return ConfusionMetrics(
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=precision,
        recall=recall,
        f1=f1,
    )


def days_to_breach_mae(rows: list[BacktestRow], method: str) -> float | None:
    errors: list[float] = []
    for row in rows:
        if (
            row.method != method
            or row.already_below
            or not row.warned
            or not row.actual_breach
            or row.predicted_days_to_breach is None
            or row.actual_days_to_breach is None
        ):
            continue
        errors.append(
            abs(row.predicted_days_to_breach - row.actual_days_to_breach)
        )
    if not errors:
        return None
    return sum(errors) / len(errors)


def shortage_error(rows: list[BacktestRow], method: str) -> float | None:
    absolute_error = 0.0
    actual_total = 0.0
    for row in rows:
        if row.method != method or not row.actual_breach:
            continue
        absolute_error += abs(row.predicted_shortage - row.actual_shortage)
        actual_total += row.actual_shortage
    if actual_total == 0:
        return None
    return absolute_error / actual_total


def warning_days_metrics(rows: list[BacktestRow], method: str) -> WarningDaysMetrics:
    # An event is one series (facility + medicine) and one actual breach date.
    events: dict[tuple[UUID, UUID, date], list[date]] = defaultdict(list)
    for row in rows:
        if row.method != method or row.already_below or not row.actual_breach:
            continue
        if row.actual_days_to_breach is None:
            continue
        breach_date = row.as_of_date + timedelta(days=row.actual_days_to_breach)
        key = (row.facility_id, row.medicine_id, breach_date)
        if row.warned:
            events[key].append(row.as_of_date)
        else:
            events.setdefault(key, [])
    detected_days: list[int] = []
    missed = 0
    for (_, _, breach_date), warned_dates in events.items():
        if warned_dates:
            detected_days.append((breach_date - min(warned_dates)).days)
        else:
            missed += 1
    if detected_days:
        mean_days: float | None = sum(detected_days) / len(detected_days)
        median_days: float | None = float(median(detected_days))
    else:
        mean_days = None
        median_days = None
    return WarningDaysMetrics(
        detected=len(detected_days),
        missed=missed,
        mean_days=mean_days,
        median_days=median_days,
    )


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower_index = floor(position)
    upper_index = min(lower_index + 1, len(ordered) - 1)
    weight = position - lower_index
    return ordered[lower_index] * (1 - weight) + ordered[upper_index] * weight


def _interval(values: list[float]) -> tuple[float | None, float | None]:
    return _percentile(values, 0.025), _percentile(values, 0.975)


def bootstrap_intervals(
    rows: list[BacktestRow],
    methods: tuple[str, ...] | list[str],
    *,
    rounds: int = DEFAULT_BOOTSTRAP_ROUNDS,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
) -> dict[str, BootstrapInterval]:
    """Bootstrap whole facility-medicine series, sharing resamples across methods."""
    if rounds < 1:
        raise ValueError("rounds must be positive")
    method_list = tuple(methods)
    series_keys = sorted(
        {(str(row.facility_id), str(row.medicine_id)) for row in rows}
    )
    series_index = {key: index for index, key in enumerate(series_keys)}
    counts: dict[str, list[list[int]]] = {
        method: [[0, 0, 0, 0] for _ in series_keys] for method in method_list
    }
    for row in rows:
        if row.method not in counts or row.already_below:
            continue
        index = series_index[(str(row.facility_id), str(row.medicine_id))]
        bucket = counts[row.method][index]
        if row.warned and row.actual_breach:
            bucket[0] += 1
        elif row.warned and not row.actual_breach:
            bucket[1] += 1
        elif not row.warned and row.actual_breach:
            bucket[2] += 1
        else:
            bucket[3] += 1

    precision_samples: dict[str, list[float]] = {method: [] for method in method_list}
    recall_samples: dict[str, list[float]] = {method: [] for method in method_list}
    recall_diff_samples: dict[str, list[float]] = {method: [] for method in method_list}

    rng = random.Random(seed)
    series_count = len(series_keys)
    for _ in range(rounds):
        sampled = [rng.randrange(series_count) for _ in range(series_count)]
        round_recall: dict[str, float | None] = {}
        for method in method_list:
            tp = fp = fn = 0
            method_counts = counts[method]
            for index in sampled:
                bucket = method_counts[index]
                tp += bucket[0]
                fp += bucket[1]
                fn += bucket[2]
            precision = _ratio(tp, tp + fp)
            recall = _ratio(tp, tp + fn)
            round_recall[method] = recall
            if precision is not None:
                precision_samples[method].append(precision)
            if recall is not None:
                recall_samples[method].append(recall)
        rop_recall = round_recall.get("rop")
        for method in method_list:
            method_recall = round_recall[method]
            if rop_recall is not None and method_recall is not None:
                recall_diff_samples[method].append(method_recall - rop_recall)

    return {
        method: BootstrapInterval(
            precision=_interval(precision_samples[method]),
            recall=_interval(recall_samples[method]),
            recall_diff_vs_rop=_interval(recall_diff_samples[method]),
        )
        for method in method_list
    }


def redistribution_coverage(
    rows: list[BacktestRow],
    method: str,
    eligible_facility_ids: set[UUID] | frozenset[UUID] | list[UUID],
) -> RedistributionMetrics:
    """Simulate deterministic one-donor-per-destination coverage per date/medicine."""
    eligible = set(eligible_facility_ids)
    grouped: dict[tuple[date, UUID], list[BacktestRow]] = defaultdict(list)
    for row in rows:
        if row.method == method:
            grouped[(row.as_of_date, row.medicine_id)].append(row)

    covered_total = 0.0
    actual_total = 0.0
    donor_transfers = 0
    unsafe_donor_transfers = 0

    for group_rows in grouped.values():
        actual_total += sum(max(row.actual_shortage, 0.0) for row in group_rows)
        by_facility = {row.facility_id: row for row in group_rows}
        donor_remaining: dict[UUID, float] = {}
        for row in group_rows:
            if row.facility_id not in eligible:
                continue
            surplus = row.stock - row.predicted_demand - row.safety_stock
            if surplus > 0:
                donor_remaining[row.facility_id] = surplus
        destinations = sorted(
            (row for row in group_rows if row.predicted_shortage > 0),
            key=lambda row: (-row.predicted_shortage, str(row.facility_id)),
        )
        donor_given: dict[UUID, float] = defaultdict(float)
        donor_edges: dict[UUID, int] = defaultdict(int)
        for destination in destinations:
            available = [
                (remaining, str(facility_id), facility_id)
                for facility_id, remaining in donor_remaining.items()
                if remaining > 0
            ]
            if not available:
                continue
            remaining, _, donor_id = max(available)
            quantity = min(remaining, destination.predicted_shortage)
            if quantity <= 0:
                continue
            donor_remaining[donor_id] -= quantity
            donor_given[donor_id] += quantity
            donor_edges[donor_id] += 1
            donor_transfers += 1
            covered_total += min(quantity, max(destination.actual_shortage, 0.0))
        for donor_id, given in donor_given.items():
            donor_row = by_facility[donor_id]
            if donor_row.stock - given - donor_row.actual_demand <= donor_row.safety_stock:
                unsafe_donor_transfers += donor_edges[donor_id]

    return RedistributionMetrics(
        covered_actual_shortage=covered_total,
        actual_shortage=actual_total,
        coverage=_ratio(covered_total, actual_total),
        donor_transfers=donor_transfers,
        unsafe_donor_transfers=unsafe_donor_transfers,
        unsafe_donor_rate=_ratio(unsafe_donor_transfers, donor_transfers),
    )


def _transfer_distance_km(
    destination_id: UUID,
    donor_id: UUID,
    facility_coordinates: dict[UUID, tuple[float, float] | None],
) -> float | None:
    destination_coords = facility_coordinates.get(destination_id)
    donor_coords = facility_coordinates.get(donor_id)
    if destination_coords is None or donor_coords is None:
        return None
    return facility_distance_km(
        destination_coords[0],
        destination_coords[1],
        donor_coords[0],
        donor_coords[1],
    )


def _donor_choice_metrics(
    rows: list[BacktestRow],
    method: str,
    eligible_facility_ids: set[UUID] | frozenset[UUID] | list[UUID],
    facility_coordinates: dict[UUID, tuple[float, float] | None],
    policy: str,
) -> DonorChoiceMetrics:
    if policy not in DONOR_CHOICE_POLICIES:
        raise ValueError(f"Unsupported donor choice policy: {policy}")
    eligible = set(eligible_facility_ids)
    with_margin = policy == "nearest_up_to_3_with_margin"
    grouped: dict[tuple[date, UUID], list[BacktestRow]] = defaultdict(list)
    for row in rows:
        if row.method == method:
            grouped[(row.as_of_date, row.medicine_id)].append(row)

    covered_total = 0.0
    actual_total = 0.0
    donor_transfers = 0
    unsafe_donor_transfers = 0
    distances: list[float] = []

    for group_rows in grouped.values():
        actual_total += sum(max(row.actual_shortage, 0.0) for row in group_rows)
        by_facility = {row.facility_id: row for row in group_rows}
        donor_remaining: dict[UUID, float] = {}
        for row in group_rows:
            if row.facility_id not in eligible:
                continue
            surplus = row.stock - row.predicted_demand - row.safety_stock
            if with_margin and surplus > 0 and row.lead_time_days > 0:
                surplus -= (
                    PLAN_DONOR_MARGIN_DAYS
                    * row.predicted_demand
                    / row.lead_time_days
                )
            if surplus > 0:
                donor_remaining[row.facility_id] = surplus
        destinations = sorted(
            (row for row in group_rows if row.predicted_shortage > 0),
            key=lambda row: (-row.predicted_shortage, str(row.facility_id)),
        )
        donor_given: dict[UUID, float] = defaultdict(float)
        donor_edges: dict[UUID, int] = defaultdict(int)
        for destination in destinations:
            remaining_shortage = destination.predicted_shortage
            destination_covered = 0.0
            if policy == "largest_single":
                available = [
                    (remaining, str(facility_id), facility_id)
                    for facility_id, remaining in donor_remaining.items()
                    if remaining > 0
                ]
                if not available:
                    continue
                remaining, _, donor_id = max(available)
                quantity = min(remaining, remaining_shortage)
                if quantity <= 0:
                    continue
                donor_remaining[donor_id] -= quantity
                donor_given[donor_id] += quantity
                donor_edges[donor_id] += 1
                donor_transfers += 1
                destination_covered += quantity
                distance = _transfer_distance_km(
                    destination.facility_id,
                    donor_id,
                    facility_coordinates,
                )
                if distance is not None:
                    distances.append(distance)
            else:
                def donor_order(donor_id: UUID) -> tuple:
                    distance = _transfer_distance_km(
                        destination.facility_id,
                        donor_id,
                        facility_coordinates,
                    )
                    distance_key = (
                        (0, distance) if distance is not None else (1, 0.0)
                    )
                    return (
                        distance_key,
                        -donor_remaining[donor_id],
                        str(donor_id),
                    )

                selected_donors = 0
                for donor_id in sorted(
                    (donor_id for donor_id, remaining in donor_remaining.items() if remaining > 0),
                    key=donor_order,
                ):
                    if selected_donors >= 3 or remaining_shortage < 1:
                        break
                    quantity = min(donor_remaining[donor_id], remaining_shortage)
                    if quantity < 1:
                        continue
                    donor_remaining[donor_id] -= quantity
                    remaining_shortage -= quantity
                    donor_given[donor_id] += quantity
                    donor_edges[donor_id] += 1
                    donor_transfers += 1
                    selected_donors += 1
                    destination_covered += quantity
                    distance = _transfer_distance_km(
                        destination.facility_id,
                        donor_id,
                        facility_coordinates,
                    )
                    if distance is not None:
                        distances.append(distance)
            covered_total += min(
                destination_covered,
                max(destination.actual_shortage, 0.0),
            )
        for donor_id, given in donor_given.items():
            donor_row = by_facility[donor_id]
            if donor_row.stock - given - donor_row.actual_demand <= donor_row.safety_stock:
                unsafe_donor_transfers += donor_edges[donor_id]

    return DonorChoiceMetrics(
        covered_actual_shortage=covered_total,
        actual_shortage=actual_total,
        coverage=_ratio(covered_total, actual_total),
        donor_transfers=donor_transfers,
        unsafe_donor_transfers=unsafe_donor_transfers,
        unsafe_donor_rate=_ratio(unsafe_donor_transfers, donor_transfers),
        mean_distance_km=(
            sum(distances) / len(distances) if distances else None
        ),
        distance_transfers=len(distances),
    )


def donor_choice_comparison(
    rows: list[BacktestRow],
    method: str,
    eligible_facility_ids: set[UUID] | frozenset[UUID] | list[UUID],
    facility_coordinates: dict[UUID, tuple[float, float] | None],
) -> dict[str, DonorChoiceMetrics]:
    """Compare single-donor choice with nearest up-to-three plans.

    Expiry is deliberately not simulated; nearest policies use straight-line
    distance (missing coordinates last), then larger remaining surplus, then
    facility id, and skip quantities below one unit. The margin policy reserves
    three days of average daily donor forecast demand before planning transfers.
    """
    return {
        policy: _donor_choice_metrics(
            rows,
            method,
            eligible_facility_ids,
            facility_coordinates,
            policy,
        )
        for policy in DONOR_CHOICE_POLICIES
    }


def _forecast_error_for_series(
    payload: tuple[list[float], list[bool], date],
) -> list[dict]:
    values, censored, start_date = payload
    rows: list[dict] = []
    for model in (
        ForecastModelCode.MOVING_AVERAGE_7D,
        ForecastModelCode.RANDOM_FOREST,
    ):
        result = evaluate_series(values, model, start_date, censored)
        if result is None:
            continue
        errors = [
            actual - predicted
            for actual, predicted in zip(result.actual, result.predicted)
        ]
        rows.append(
            {
                "model": model.value,
                "status": "MEASURED",
                "observations": result.observations,
                "absolute_error": sum(abs(error) for error in errors),
                "squared_error": sum(error * error for error in errors),
                "actual_total": sum(abs(value) for value in result.actual),
            }
        )
    return rows


def forecast_error_metrics(
    db: Session,
    *,
    start: date | None = None,
    end: date | None = None,
    workers: int = 1,
) -> list[dict]:
    """Pooled existing MA7/Random Forest holdout error metrics without saving an experiment."""
    if workers < 1:
        raise ValueError("workers must be at least 1")
    end = end or date.today()
    start = start or end - timedelta(days=729)
    pairs = db.execute(
        select(
            InventoryTransaction.facility_id,
            InventoryTransaction.medicine_id,
            func.min(InventoryTransaction.transaction_date),
            func.max(InventoryTransaction.transaction_date),
        )
        .where(
            InventoryTransaction.transaction_type == InventoryTransactionType.CONSUMPTION,
            analysis_transaction_filter(),
            InventoryTransaction.transaction_date >= start,
            InventoryTransaction.transaction_date <= end,
        )
        .group_by(InventoryTransaction.facility_id, InventoryTransaction.medicine_id)
        .order_by(InventoryTransaction.facility_id, InventoryTransaction.medicine_id)
    ).all()
    facilities = {facility.id: facility for facility in db.scalars(select(Facility))}
    medicines = {medicine.id: medicine for medicine in db.scalars(select(Medicine))}
    pairs = sorted(
        pairs,
        key=lambda pair: (facilities[pair[0]].code, medicines[pair[1]].code),
    )
    payloads: list[tuple[list[float], list[bool], date]] = []
    for facility_id, medicine_id, first, last in pairs:
        series = build_demand_series(
            db, facility_id, medicine_id, max(first, start), min(last, end)
        )
        if not series.dates:
            continue
        payloads.append((series.values, series.censored, series.dates[0]))
    if workers > 1 and len(payloads) > 1:
        with ProcessPoolExecutor(max_workers=workers) as executor:
            series_rows = list(executor.map(_forecast_error_for_series, payloads))
    else:
        series_rows = [_forecast_error_for_series(payload) for payload in payloads]
    rows = [row for group in series_rows for row in group]
    return aggregate_rows(rows)
