from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    MLModelVersion,
    RiskLevel,
)
from app.services.forecasting import build_demand_series, generate_forecast
from app.services.risk import generate_risk_assessment

TODAY = date(2026, 10, 18)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def prepare_old_consumption(db, *, balance: Decimal | None):
    facility = Facility(code="SF-F", name="Stockout Forecast Facility", is_active=True)
    medicine = Medicine(
        code="SF-M", generic_name="Paracetamol", unit_of_measure="unit", is_active=True
    )
    model = MLModelVersion(
        code=ForecastModelCode.MOVING_AVERAGE_7D,
        name="Moving Average 7D",
        algorithm="Moving Average",
        version="1.0",
        is_active=True,
    )
    db.add_all([facility, medicine, model])
    db.flush()
    if balance is not None:
        db.add(
            InventoryBalance(
                facility_id=facility.id,
                medicine_id=medicine.id,
                quantity_on_hand=balance,
            )
        )
        db.add(
            FacilityMedicinePolicy(
                facility_id=facility.id,
                medicine_id=medicine.id,
                safety_stock=Decimal("50"),
                reorder_point=Decimal("100"),
                lead_time_days=7,
            )
        )

    latest = TODAY - timedelta(days=11)
    start = latest - timedelta(days=59)
    receipt = Decimal("600") + (balance or Decimal("0"))
    db.add(
        InventoryTransaction(
            facility_id=facility.id,
            medicine_id=medicine.id,
            transaction_type=InventoryTransactionType.RECEIPT,
            quantity=receipt,
            transaction_date=start,
            created_by=facility.id,
        )
    )
    for offset in range(60):
        db.add(
            InventoryTransaction(
                facility_id=facility.id,
                medicine_id=medicine.id,
                transaction_type=InventoryTransactionType.CONSUMPTION,
                quantity=Decimal("10"),
                transaction_date=start + timedelta(days=offset),
                created_by=facility.id,
            )
        )
    db.commit()
    return facility, medicine


def test_out_of_stock_empty_days_forecast_succeeds_and_are_censored(db):
    facility, medicine = prepare_old_consumption(db, balance=Decimal("0"))
    run = generate_forecast(
        db,
        facility.id,
        medicine.id,
        ForecastModelCode.MOVING_AVERAGE_7D,
        14,
        90,
        as_of=TODAY,
    )
    assert run.training_end_date == TODAY - timedelta(days=1)
    assert run.stockout_days_corrected == 11
    series = build_demand_series(
        db, facility.id, medicine.id, run.training_start_date, run.training_end_date
    )
    latest_record = TODAY - timedelta(days=11)
    empty_flags = [
        flag for day, flag in zip(series.dates, series.censored) if day > latest_record
    ]
    assert len(empty_flags) == 10
    assert all(empty_flags)
    assert all(
        value > 0
        for day, value in zip(series.dates, series.values)
        if day > latest_record
    )
    predictions = list(
        db.scalars(
            select(ForecastPoint.predicted_demand).where(
                ForecastPoint.forecast_run_id == run.id
            )
        ).all()
    )
    assert predictions
    assert all(prediction > 0 for prediction in predictions)


def test_out_of_stock_forecast_run_supports_critical_risk_assessment(db):
    facility, medicine = prepare_old_consumption(db, balance=Decimal("0"))
    run = generate_forecast(
        db,
        facility.id,
        medicine.id,
        ForecastModelCode.MOVING_AVERAGE_7D,
        14,
        90,
        as_of=TODAY,
    )
    assessment = generate_risk_assessment(
        db, facility.id, medicine.id, run.id, assessment_date=TODAY
    )
    assert assessment.forecast_run_id == run.id
    assert assessment.currently_out_of_stock is True
    assert assessment.risk_level == RiskLevel.CRITICAL
    assert assessment.days_to_breach == 0


def test_positive_stock_with_old_records_is_still_rejected(db):
    facility, medicine = prepare_old_consumption(db, balance=Decimal("5"))
    with pytest.raises(HTTPException) as error:
        generate_forecast(
            db,
            facility.id,
            medicine.id,
            ForecastModelCode.MOVING_AVERAGE_7D,
            14,
            90,
            as_of=TODAY,
        )
    assert error.value.status_code == 422
    assert "out of date" in error.value.detail.lower()
    assert db.scalars(select(ForecastRun)).all() == []


def test_no_balance_row_with_old_records_is_still_rejected(db):
    facility, medicine = prepare_old_consumption(db, balance=None)
    with pytest.raises(HTTPException) as error:
        generate_forecast(
            db,
            facility.id,
            medicine.id,
            ForecastModelCode.MOVING_AVERAGE_7D,
            14,
            90,
            as_of=TODAY,
        )
    assert error.value.status_code == 422
    assert "out of date" in error.value.detail.lower()
    assert db.scalars(select(ForecastRun)).all() == []
