from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from math import sqrt
from statistics import mean, pstdev
from typing import NamedTuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.core import (
    Facility,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    MLModelVersion,
)

try:
    from sklearn.ensemble import RandomForestRegressor
except ImportError:  # pragma: no cover - runtime dependency guard
    RandomForestRegressor = None


@dataclass
class ForecastResult:
    predictions: list[tuple[date, float, float | None, float | None]]
    mae: float | None


class DemandSeries(NamedTuple):
    dates: list[date]
    values: list[float]
    censored: list[bool]


ANALYTICS_EXCLUDED_REFERENCE_PREFIX = "QA-"
MAX_DATA_AGE_DAYS = 7
INCREASE_TRANSACTION_TYPES = {
    InventoryTransactionType.RECEIPT,
    InventoryTransactionType.ADJUSTMENT_IN,
    InventoryTransactionType.TRANSFER_IN,
}


def analysis_transaction_filter() -> ColumnElement[bool]:
    """Keep verification movements in the ledger while excluding them from analytics."""
    return or_(
        InventoryTransaction.reference_number.is_(None),
        InventoryTransaction.reference_number.not_ilike(f"{ANALYTICS_EXCLUDED_REFERENCE_PREFIX}%"),
    )


def build_daily_consumption(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    start_date: date,
    end_date: date,
) -> list[tuple[date, float]]:
    rows = db.execute(
        select(InventoryTransaction.transaction_date, InventoryTransaction.quantity)
        .where(
            InventoryTransaction.facility_id == facility_id,
            InventoryTransaction.medicine_id == medicine_id,
            InventoryTransaction.transaction_type == InventoryTransactionType.CONSUMPTION,
            analysis_transaction_filter(),
            InventoryTransaction.transaction_date >= start_date,
            InventoryTransaction.transaction_date <= end_date,
        )
        .order_by(InventoryTransaction.transaction_date)
    ).all()

    totals: dict[date, float] = {}
    for transaction_date, quantity in rows:
        totals[transaction_date] = totals.get(transaction_date, 0.0) + float(quantity)

    result: list[tuple[date, float]] = []
    cursor = start_date
    while cursor <= end_date:
        result.append((cursor, totals.get(cursor, 0.0)))
        cursor += timedelta(days=1)
    return result


def build_demand_series(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    start_date: date,
    end_date: date,
) -> DemandSeries:
    """Return observed consumption with stockout days estimated without future leakage."""
    if start_date > end_date:
        return DemandSeries([], [], [])

    raw_daily = build_daily_consumption(db, facility_id, medicine_id, start_date, end_date)
    balance = db.scalar(
        select(InventoryBalance).where(
            InventoryBalance.facility_id == facility_id,
            InventoryBalance.medicine_id == medicine_id,
        )
    )
    if balance is None:
        return DemandSeries(
            [day for day, _ in raw_daily],
            [value for _, value in raw_daily],
            [False] * len(raw_daily),
        )

    ledger_rows = db.execute(
        select(
            InventoryTransaction.transaction_date,
            InventoryTransaction.transaction_type,
            InventoryTransaction.quantity,
        ).where(
            InventoryTransaction.facility_id == facility_id,
            InventoryTransaction.medicine_id == medicine_id,
        )
    ).all()
    earliest = min((row[0] for row in ledger_rows), default=None)
    observed_start = (
        earliest if earliest is not None and earliest < start_date else start_date
    )
    if observed_start == start_date:
        observed_daily = raw_daily
    else:
        observed_daily = build_daily_consumption(
            db, facility_id, medicine_id, observed_start, end_date
        )
    observed_values = {day: value for day, value in observed_daily}

    net_by_date: dict[date, Decimal] = defaultdict(Decimal)
    for transaction_date, transaction_type, quantity in ledger_rows:
        signed = Decimal(quantity) if transaction_type in INCREASE_TRANSACTION_TYPES else -Decimal(quantity)
        net_by_date[transaction_date] += signed

    later_sum = sum(
        (quantity for day, quantity in net_by_date.items() if day > end_date),
        Decimal("0"),
    )
    end_of_day_balance: dict[date, Decimal] = {}
    cursor = end_date
    while cursor >= observed_start:
        end_of_day_balance[cursor] = Decimal(balance.quantity_on_hand) - later_sum
        later_sum += net_by_date.get(cursor, Decimal("0"))
        cursor -= timedelta(days=1)

    dates: list[date] = []
    values: list[float] = []
    censored: list[bool] = []
    uncensored_history: deque[float] = deque(maxlen=28)
    cursor = observed_start
    while cursor <= end_date:
        observed = observed_values.get(cursor, 0.0)
        if earliest is not None and cursor < earliest:
            corrected = observed
            is_censored = False
        else:
            is_censored = end_of_day_balance[cursor] <= 0
            if is_censored:
                corrected = (
                    max(observed, mean(uncensored_history))
                    if uncensored_history
                    else observed
                )
            else:
                corrected = observed
                uncensored_history.append(observed)
        if cursor >= start_date:
            dates.append(cursor)
            values.append(corrected)
            censored.append(is_censored)
        cursor += timedelta(days=1)
    return DemandSeries(dates, values, censored)


def _moving_average_predict(values: list[float], horizon: int, window: int = 7) -> ForecastResult:
    if len(values) < window:
        raise ValueError(f"At least {window} historical observations are required")

    holdout = min(7, max(1, len(values) // 5))
    train = values[:-holdout]
    actual = values[-holdout:]
    evaluation_predictions: list[float] = []
    history = train[:]
    for actual_value in actual:
        prediction = mean(history[-window:])
        evaluation_predictions.append(prediction)
        history.append(actual_value)
    mae = mean(abs(a - p) for a, p in zip(actual, evaluation_predictions))

    history = values[:]
    point_values: list[float] = []
    for _ in range(horizon):
        prediction = max(0.0, mean(history[-window:]))
        point_values.append(prediction)
        history.append(prediction)

    residuals = [a - p for a, p in zip(actual, evaluation_predictions)]
    residual_std = pstdev(residuals) if len(residuals) > 1 else 0.0
    margin = 1.96 * residual_std
    return ForecastResult(
        predictions=[(date.today(), value, max(0.0, value - margin), value + margin) for value in point_values],
        mae=mae,
    )


def _rf_features(series: list[float], index: int, start_date: date = date(2024, 1, 1)) -> list[float]:
    return [
        series[index - 1],
        series[index - 7],
        mean(series[index - 7 : index]),
        mean(series[max(0, index - 28) : index]),
        float((start_date + timedelta(days=index)).weekday()),
    ]


def _random_forest_predict(
    values: list[float],
    horizon: int,
    start_date: date = date(2024, 1, 1),
    *,
    compute_bounds: bool = True,
    n_jobs: int = -1,
) -> ForecastResult:
    if RandomForestRegressor is None:
        raise RuntimeError("scikit-learn is required for RANDOM_FOREST forecasts")
    if len(values) < 28:
        raise ValueError("At least 28 daily observations are required for RANDOM_FOREST")

    holdout = min(7, max(3, len(values) // 8))
    split = len(values) - holdout
    if split <= 28:
        raise ValueError("Insufficient observations after feature construction")

    mae: float | None = None
    margin = 0.0
    eval_predictions: list[float] = []
    if compute_bounds:
        train_values = values[:split]

        x_train = [_rf_features(train_values, i, start_date) for i in range(28, len(train_values))]
        y_train = train_values[28:]
        if not x_train:
            raise ValueError("Insufficient observations after feature construction")

        model = RandomForestRegressor(
            n_estimators=200,
            max_depth=12,
            min_samples_leaf=2,
            random_state=42,
            n_jobs=n_jobs,
        )
        model.fit(x_train, y_train)

        eval_history = train_values[:]
        for idx in range(split, len(values)):
            pred = max(0.0, float(model.predict([_rf_features(eval_history, len(eval_history), start_date)])[0]))
            eval_predictions.append(pred)
            eval_history.append(values[idx])
        mae = mean(abs(a - p) for a, p in zip(values[split:], eval_predictions))

        residuals = [a - p for a, p in zip(values[split:], eval_predictions)]
        residual_std = pstdev(residuals) if len(residuals) > 1 else 0.0
        margin = 1.96 * residual_std

    full_x = [_rf_features(values, i, start_date) for i in range(28, len(values))]
    full_y = values[28:]
    if not full_x:
        raise ValueError("Insufficient observations after feature construction")
    full_model = RandomForestRegressor(
        n_estimators=200,
        max_depth=12,
        min_samples_leaf=2,
        random_state=42,
        n_jobs=n_jobs,
    )
    full_model.fit(full_x, full_y)

    history = values[:]
    predictions: list[float] = []
    for _ in range(horizon):
        pred = max(0.0, float(full_model.predict([_rf_features(history, len(history), start_date)])[0]))
        predictions.append(pred)
        history.append(pred)

    if compute_bounds:
        return ForecastResult(
            predictions=[(date.today(), value, max(0.0, value - margin), value + margin) for value in predictions],
            mae=mae,
        )
    return ForecastResult(
        predictions=[(date.today(), value, None, None) for value in predictions],
        mae=None,
    )


def _forecast_result(
    values: list[float],
    model_code: ForecastModelCode,
    horizon: int,
    start_date: date = date(2024, 1, 1),
    *,
    compute_bounds: bool = True,
    n_jobs: int = -1,
) -> ForecastResult:
    if model_code == ForecastModelCode.MOVING_AVERAGE_7D:
        return _moving_average_predict(values, horizon)
    if model_code == ForecastModelCode.RANDOM_FOREST:
        return _random_forest_predict(
            values,
            horizon,
            start_date,
            compute_bounds=compute_bounds,
            n_jobs=n_jobs,
        )
    raise ValueError(f"Unsupported model: {model_code}")


def generate_forecast(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    model_code: ForecastModelCode,
    horizon_days: int,
    lookback_days: int,
    as_of: date | None = None,
    commit: bool = True,
) -> ForecastRun:
    facility = db.get(Facility, facility_id)
    medicine = db.get(Medicine, medicine_id)
    if facility is None or not facility.is_active:
        raise HTTPException(status_code=404, detail="Facility not found")
    if medicine is None or not medicine.is_active:
        raise HTTPException(status_code=404, detail="Medicine not found")

    model_version = db.scalar(
        select(MLModelVersion).where(MLModelVersion.code == model_code, MLModelVersion.is_active.is_(True))
    )
    if model_version is None:
        raise HTTPException(status_code=400, detail=f"Forecast model {model_code} is not configured")

    today = as_of or date.today()
    latest = db.scalar(
        select(InventoryTransaction.transaction_date)
        .where(
            InventoryTransaction.facility_id == facility_id,
            InventoryTransaction.medicine_id == medicine_id,
            InventoryTransaction.transaction_date <= today,
            analysis_transaction_filter(),
        )
        .order_by(InventoryTransaction.transaction_date.desc())
        .limit(1)
    )
    if latest is None:
        raise HTTPException(
            status_code=422,
            detail="Insufficient consumption history: at least 7 non-zero consumption days are required",
        )
    balance = db.scalar(
        select(InventoryBalance).where(
            InventoryBalance.facility_id == facility_id,
            InventoryBalance.medicine_id == medicine_id,
        )
    )
    out_of_stock = balance is not None and Decimal(balance.quantity_on_hand) <= 0
    if not out_of_stock and (today - latest).days > MAX_DATA_AGE_DAYS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Stock records are out of date: the latest record is {latest.isoformat()}. "
                f"Forecasts need a record within the last {MAX_DATA_AGE_DAYS} days."
            ),
        )

    end = (
        today - timedelta(days=1)
        if out_of_stock
        else min(latest, today - timedelta(days=1))
    )
    start_date = end - timedelta(days=lookback_days - 1)
    daily = build_daily_consumption(db, facility_id, medicine_id, start_date, end)
    raw_values = [value for _, value in daily]

    if sum(1 for value in raw_values if value > 0) < 7:
        raise HTTPException(
            status_code=422,
            detail="Insufficient consumption history: at least 7 non-zero consumption days are required",
        )
    series = build_demand_series(db, facility_id, medicine_id, start_date, end)
    values = series.values
    censored = series.censored

    if model_code == ForecastModelCode.RANDOM_FOREST and len(values) < 28:
        raise HTTPException(status_code=422, detail="RANDOM_FOREST requires at least 28 daily observations")

    gap = (today - end).days
    try:
        result = _forecast_result(values, model_code, horizon_days + gap, start_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    evaluation = evaluate_series(values, model_code, start_date, censored)
    forecast_start = today + timedelta(days=1)
    run = ForecastRun(
        facility_id=facility_id,
        medicine_id=medicine_id,
        model_version_id=model_version.id,
        forecast_start_date=forecast_start,
        horizon_days=horizon_days,
        training_start_date=start_date,
        training_end_date=end,
        data_points_used=len(values),
        mae=Decimal(str(round(evaluation.mae, 4))) if evaluation else None,
        status=ForecastRunStatus.COMPLETED,
        stockout_days_corrected=sum(1 for flag in censored if flag),
    )
    db.add(run)
    db.flush()

    for offset, (_, predicted, lower, upper) in enumerate(result.predictions[gap:], start=1):
        actual_date = forecast_start + timedelta(days=offset - 1)
        db.add(
            ForecastPoint(
                forecast_run_id=run.id,
                target_date=actual_date,
                predicted_demand=Decimal(str(round(predicted, 4))),
                lower_bound=Decimal(str(round(lower, 4))) if lower is not None else None,
                upper_bound=Decimal(str(round(upper, 4))) if upper is not None else None,
            )
        )
    db.flush()
    if commit:
        db.commit()
        db.refresh(run)
    return run


@dataclass(frozen=True)
class EvaluationResult:
    model: ForecastModelCode
    training_observations: int
    observations: int
    mae: float
    rmse: float
    wape: float | None
    actual: list[float]
    predicted: list[float]


MIN_TRAIN_DAYS = 42
HOLDOUT_DAYS = 14
FEATURE_NAMES = (
    "lag_1_consumption", "lag_7_consumption", "rolling_mean_7d",
    "rolling_mean_28d", "day_of_week",
)


def evaluate_series(
    values: list[float], model_code: ForecastModelCode,
    start_date: date = date(2024, 1, 1),
    censored: list[bool] | None = None,
) -> EvaluationResult | None:
    """Evaluate one-step predictions on the final 14 days without future leakage.

    Training precedes every holdout target. Earlier holdout actuals may be used
    for later one-step predictions, but the fitted RF is never retrained on them.
    Censored holdout days still provide lag history but are excluded from scoring.
    """
    if len(values) < MIN_TRAIN_DAYS + HOLDOUT_DAYS:
        return None
    flags = list(censored) if censored is not None else [False] * len(values)
    if len(flags) != len(values):
        raise ValueError("censored flags must align with values")
    split = len(values) - HOLDOUT_DAYS
    train, actual = values[:split], values[split:]
    holdout_flags = flags[split:]
    scored_actual = [
        value for value, flag in zip(actual, holdout_flags) if not flag
    ]
    if sum(value > 0 for value in train) < 14 or sum(value > 0 for value in scored_actual) < 2:
        return None
    model = None
    if model_code == ForecastModelCode.RANDOM_FOREST:
        if RandomForestRegressor is None:
            raise RuntimeError("scikit-learn is required for RANDOM_FOREST evaluation")
        model = RandomForestRegressor(
            n_estimators=200, max_depth=12, min_samples_leaf=2,
            random_state=42, n_jobs=1,
        )
        model.fit(
            [_rf_features(train, index, start_date) for index in range(28, split)],
            train[28:],
        )
    elif model_code != ForecastModelCode.MOVING_AVERAGE_7D:
        raise ValueError(f"Unsupported model: {model_code}")
    history = train[:]
    scored_predictions: list[float] = []
    for value, flag in zip(actual, holdout_flags):
        predicted = (mean(history[-7:]) if model is None else
                     float(model.predict([_rf_features(history, len(history), start_date)])[0]))
        predicted = max(0.0, predicted)
        if not flag:
            scored_predictions.append(predicted)
        history.append(value)
    errors = [a - p for a, p in zip(scored_actual, scored_predictions)]
    total_actual = sum(abs(value) for value in scored_actual)
    return EvaluationResult(
        model=model_code, training_observations=split, observations=len(scored_actual),
        mae=mean(abs(error) for error in errors),
        rmse=sqrt(mean(error * error for error in errors)),
        wape=100 * sum(abs(error) for error in errors) / total_actual if total_actual else None,
        actual=scored_actual, predicted=scored_predictions,
    )
