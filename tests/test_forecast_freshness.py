from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    Facility,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    MLModelVersion,
    Role,
    RoleCode,
    User,
)
from app.services.forecasting import generate_forecast

TODAY = date(2026, 10, 18)


def _build_env(db: Session) -> SimpleNamespace:
    role = Role(code=RoleCode.SUPPLY_CHAIN_MANAGER, name="Supply Chain Manager")
    actor = User(
        email="forecast@test.example",
        full_name="Synthetic Forecaster",
        password_hash="not-a-real-hash",
        role=role,
    )
    facility = Facility(
        code="FRESH-1",
        name="Freshness Facility",
        transfer_eligible=True,
        is_active=True,
    )
    medicine = Medicine(
        code="FRESH-PARA",
        generic_name="Paracetamol",
        unit_of_measure="unit",
        is_active=True,
    )
    monthly_model = MLModelVersion(
        code=ForecastModelCode.MOVING_AVERAGE_7D,
        name="Moving Average 7D",
        algorithm="Moving Average",
        version="1.0",
        is_active=True,
    )
    forest_model = MLModelVersion(
        code=ForecastModelCode.RANDOM_FOREST,
        name="Random Forest",
        algorithm="Random Forest",
        version="1.0",
        is_active=True,
    )
    db.add_all([role, actor, facility, medicine, monthly_model, forest_model])
    db.commit()
    return SimpleNamespace(
        db=db,
        actor=actor,
        facility=facility,
        medicine=medicine,
    )


@pytest.fixture
def env_factory():
    sessions: list[tuple[Session, object]] = []

    def build() -> SimpleNamespace:
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        db = Session(engine)
        sessions.append((db, engine))
        return _build_env(db)

    yield build
    for db, engine in sessions:
        db.close()
        engine.dispose()


@pytest.fixture
def env(env_factory):
    return env_factory()


def _add_transaction(
    env: SimpleNamespace,
    transaction_date: date,
    quantity: Decimal,
    reference_number: str | None = None,
    transaction_type: InventoryTransactionType = InventoryTransactionType.CONSUMPTION,
) -> None:
    env.db.add(
        InventoryTransaction(
            facility_id=env.facility.id,
            medicine_id=env.medicine.id,
            transaction_type=transaction_type,
            quantity=Decimal(quantity),
            transaction_date=transaction_date,
            reference_number=reference_number,
            created_by=env.actor.id,
        )
    )


def _add_history(
    env: SimpleNamespace,
    end_date: date,
    quantity: Decimal = Decimal("10"),
    days: int = 90,
) -> None:
    start = end_date - timedelta(days=days - 1)
    for offset in range(days):
        day = start + timedelta(days=offset)
        value = quantity(day) if callable(quantity) else quantity
        _add_transaction(env, day, value)
    env.db.commit()


def _generate(
    env: SimpleNamespace,
    model_code: ForecastModelCode = ForecastModelCode.MOVING_AVERAGE_7D,
    horizon_days: int = 14,
    lookback_days: int = 90,
) -> ForecastRun:
    return generate_forecast(
        env.db,
        env.facility.id,
        env.medicine.id,
        model_code,
        horizon_days,
        lookback_days,
        as_of=TODAY,
    )


def _points(env: SimpleNamespace) -> list[ForecastPoint]:
    return list(
        env.db.scalars(select(ForecastPoint).order_by(ForecastPoint.target_date)).all()
    )


def test_stale_records_are_rejected_without_saving_forecast(env):
    latest = TODAY - timedelta(days=30)
    _add_history(env, latest)
    with pytest.raises(HTTPException) as error:
        _generate(env)
    assert error.value.status_code == 422
    assert latest.isoformat() in error.value.detail
    assert env.db.scalars(select(ForecastRun)).all() == []


def test_seven_day_old_record_succeeds_and_eight_day_old_is_rejected(env_factory):
    seven_days_old = env_factory()
    _add_history(seven_days_old, TODAY - timedelta(days=7))
    run = _generate(seven_days_old)
    assert run.horizon_days == 14

    eight_days_old = env_factory()
    latest = TODAY - timedelta(days=8)
    _add_history(eight_days_old, latest)
    with pytest.raises(HTTPException) as error:
        _generate(eight_days_old)
    assert error.value.status_code == 422
    assert latest.isoformat() in error.value.detail
    assert eight_days_old.db.scalars(select(ForecastRun)).all() == []


def test_missing_recent_days_keep_constant_forecast_and_shift_training_end(env):
    latest = TODAY - timedelta(days=5)
    _add_history(env, latest)
    run = _generate(env)
    points = _points(env)
    assert [point.target_date for point in points] == [
        TODAY + timedelta(days=offset) for offset in range(1, 15)
    ]
    assert all(point.predicted_demand == Decimal("10") for point in points)
    assert run.training_end_date == latest


def test_today_record_is_excluded_and_forecast_stays_at_history_level(env):
    yesterday = TODAY - timedelta(days=1)
    _add_history(env, yesterday)
    _add_transaction(env, TODAY, Decimal("1"))
    env.db.commit()
    run = _generate(env)
    points = _points(env)
    assert len(points) == 14
    assert all(point.predicted_demand == Decimal("10") for point in points)
    assert run.training_end_date == yesterday


def test_random_forest_forecast_peak_aligns_with_monday(env):
    latest = TODAY - timedelta(days=5)
    _add_history(
        env,
        latest,
        quantity=lambda day: Decimal("20") if day.weekday() == 0 else Decimal("10"),
    )
    _generate(env, model_code=ForecastModelCode.RANDOM_FOREST, horizon_days=7)
    points = _points(env)
    assert len(points) == 7
    largest = max(points, key=lambda point: point.predicted_demand)
    assert largest.target_date.weekday() == 0


def test_qa_reference_record_does_not_refresh_stale_history(env):
    latest = TODAY - timedelta(days=30)
    _add_history(env, latest)
    _add_transaction(env, TODAY, Decimal("10"), reference_number="QA-1")
    env.db.commit()
    with pytest.raises(HTTPException) as error:
        _generate(env)
    assert error.value.status_code == 422
    assert latest.isoformat() in error.value.detail
    assert env.db.scalars(select(ForecastRun)).all() == []


def test_no_records_returns_insufficient_consumption_history(env):
    with pytest.raises(HTTPException) as error:
        _generate(env)
    assert error.value.status_code == 422
    assert "Insufficient consumption history" in error.value.detail
