from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.api.routes.forecasts import create_forecast
from app.db.base import Base
from app.models.core import (
    Facility,
    ForecastModelCode,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    MLModelVersion,
)
from app.schemas.forecasts import ForecastGenerateRequest
from app.services.analytics import evaluate_network
from app.services.forecasting import (
    _moving_average_predict,
    build_daily_consumption,
    build_demand_series,
    evaluate_series,
    generate_forecast,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def setup_pair(db, *, balance: Decimal | None = None):
    suffix = uuid4().hex[:8]
    facility = Facility(
        code=f"SD-F-{suffix}", name=f"Stockout Demand Facility {suffix}", is_active=True
    )
    medicine = Medicine(
        code=f"SD-M-{suffix}", generic_name="Paracetamol", unit_of_measure="unit", is_active=True
    )
    model = db.scalar(
        select(MLModelVersion).where(
            MLModelVersion.code == ForecastModelCode.MOVING_AVERAGE_7D
        )
    )
    if model is None:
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
        db.flush()
    return facility, medicine, model


def add_tx(
    db,
    facility,
    medicine,
    day: date,
    kind: InventoryTransactionType,
    quantity: str | int,
    reference_number: str | None = None,
):
    db.add(
        InventoryTransaction(
            facility_id=facility.id,
            medicine_id=medicine.id,
            transaction_type=kind,
            quantity=Decimal(str(quantity)),
            transaction_date=day,
            reference_number=reference_number,
            created_by=facility.id,
        )
    )


def test_balance_reconstruction_includes_receipts_adjustments_transfers_and_qa(db):
    facility, medicine, _ = setup_pair(db, balance=Decimal("5"))
    d0 = date(2026, 1, 1)
    rows = [
        (0, InventoryTransactionType.RECEIPT, 10, None),
        (1, InventoryTransactionType.CONSUMPTION, 4, None),
        (2, InventoryTransactionType.ADJUSTMENT_OUT, 6, "QA-STOCKOUT-CHECK"),
        (3, InventoryTransactionType.TRANSFER_IN, 5, None),
        (4, InventoryTransactionType.TRANSFER_OUT, 2, None),
        (5, InventoryTransactionType.ADJUSTMENT_IN, 2, None),
        (6, InventoryTransactionType.ADJUSTMENT_OUT, 1, None),
        (7, InventoryTransactionType.CONSUMPTION, 4, None),
        (8, InventoryTransactionType.RECEIPT, 10, None),
        (9, InventoryTransactionType.CONSUMPTION, 5, None),
    ]
    for offset, kind, quantity, reference in rows:
        add_tx(db, facility, medicine, d0 + timedelta(days=offset), kind, quantity, reference)
    db.commit()

    series = build_demand_series(db, facility.id, medicine.id, d0, d0 + timedelta(days=9))

    assert series.dates == [d0 + timedelta(days=offset) for offset in range(10)]
    assert series.censored == [
        False, False, True, False, False, False, False, True, False, False
    ]
    assert series.values == pytest.approx([0, 4, 2, 0, 0, 0, 0, 4, 0, 5])
    raw = build_daily_consumption(db, facility.id, medicine.id, d0, d0 + timedelta(days=9))
    assert [value for _, value in raw] == pytest.approx([0, 4, 0, 0, 0, 0, 0, 4, 0, 5])


def test_partial_day_stockout_long_stockout_and_start_of_history(db):
    d0 = date(2026, 2, 1)

    partial_facility, partial_medicine, _ = setup_pair(db, balance=Decimal("0"))
    add_tx(db, partial_facility, partial_medicine, d0, InventoryTransactionType.RECEIPT, 53)
    for offset in range(5):
        add_tx(
            db, partial_facility, partial_medicine, d0 + timedelta(days=offset),
            InventoryTransactionType.CONSUMPTION, 10,
        )
    add_tx(
        db, partial_facility, partial_medicine, d0 + timedelta(days=5),
        InventoryTransactionType.CONSUMPTION, 3,
    )
    partial = build_demand_series(
        db, partial_facility.id, partial_medicine.id, d0, d0 + timedelta(days=5)
    )
    assert partial.censored == [False] * 5 + [True]
    assert partial.values == pytest.approx([10, 10, 10, 10, 10, 10])

    long_facility, long_medicine, _ = setup_pair(db, balance=Decimal("0"))
    add_tx(db, long_facility, long_medicine, d0, InventoryTransactionType.RECEIPT, 100)
    for offset in range(10):
        add_tx(
            db, long_facility, long_medicine, d0 + timedelta(days=offset),
            InventoryTransactionType.CONSUMPTION, 10,
        )
    for offset in range(10, 20):
        add_tx(
            db, long_facility, long_medicine, d0 + timedelta(days=offset),
            InventoryTransactionType.CONSUMPTION, 0,
        )
    long_series = build_demand_series(
        db, long_facility.id, long_medicine.id, d0, d0 + timedelta(days=19)
    )
    assert long_series.censored == [False] * 9 + [True] * 11
    assert long_series.values == pytest.approx([10] * 20)

    start_facility, start_medicine, _ = setup_pair(db, balance=Decimal("10"))
    add_tx(db, start_facility, start_medicine, d0, InventoryTransactionType.RECEIPT, 6)
    add_tx(db, start_facility, start_medicine, d0, InventoryTransactionType.CONSUMPTION, 2)
    add_tx(db, start_facility, start_medicine, d0, InventoryTransactionType.ADJUSTMENT_OUT, 4)
    add_tx(
        db, start_facility, start_medicine, d0 + timedelta(days=1),
        InventoryTransactionType.RECEIPT, 10,
    )
    start_series = build_demand_series(
        db, start_facility.id, start_medicine.id, d0, d0 + timedelta(days=1)
    )
    assert start_series.censored == [True, False]
    assert start_series.values == pytest.approx([2, 0])


def test_no_balance_row_means_no_censoring_and_zero_with_stock_stays_zero(db):
    d0 = date(2026, 3, 1)
    no_balance_facility, no_balance_medicine, _ = setup_pair(db, balance=None)
    for offset in range(3):
        add_tx(
            db, no_balance_facility, no_balance_medicine, d0 + timedelta(days=offset),
            InventoryTransactionType.CONSUMPTION, 7,
        )
    no_balance = build_demand_series(
        db, no_balance_facility.id, no_balance_medicine.id, d0, d0 + timedelta(days=2)
    )
    assert no_balance.censored == [False, False, False]
    assert no_balance.values == pytest.approx([7, 7, 7])

    stocked_facility, stocked_medicine, _ = setup_pair(db, balance=Decimal("90"))
    add_tx(db, stocked_facility, stocked_medicine, d0, InventoryTransactionType.RECEIPT, 100)
    add_tx(
        db, stocked_facility, stocked_medicine, d0 + timedelta(days=1),
        InventoryTransactionType.CONSUMPTION, 10,
    )
    stocked = build_demand_series(
        db, stocked_facility.id, stocked_medicine.id, d0, d0 + timedelta(days=2)
    )
    assert stocked.censored == [False, False, False]
    assert stocked.values == pytest.approx([0, 10, 0])


def test_changing_later_data_does_not_change_earlier_estimate(db):
    facility, medicine, _ = setup_pair(db, balance=Decimal("0"))
    d0 = date(2026, 4, 1)
    add_tx(db, facility, medicine, d0, InventoryTransactionType.RECEIPT, 100)
    for offset in range(10):
        add_tx(
            db, facility, medicine, d0 + timedelta(days=offset),
            InventoryTransactionType.CONSUMPTION, 10,
        )
    add_tx(
        db, facility, medicine, d0 + timedelta(days=10),
        InventoryTransactionType.CONSUMPTION, 0,
    )
    db.commit()
    before = build_demand_series(
        db, facility.id, medicine.id, d0, d0 + timedelta(days=10)
    )
    assert before.censored[-1] is True
    assert before.values[-1] == pytest.approx(10)

    later = d0 + timedelta(days=12)
    add_tx(db, facility, medicine, later, InventoryTransactionType.RECEIPT, 200)
    add_tx(db, facility, medicine, later, InventoryTransactionType.CONSUMPTION, 150)
    balance = db.get(InventoryBalance, db.query(InventoryBalance).first().id)
    balance.quantity_on_hand = Decimal("50")
    db.commit()

    after = build_demand_series(
        db, facility.id, medicine.id, d0, d0 + timedelta(days=10)
    )
    assert after.values == before.values
    assert after.censored == before.censored


def test_censored_holdout_days_are_not_scored_but_still_supply_lag_history():
    values = [10.0] * 76 + [20.0] * 14
    values[80] = 1000.0
    censored = [False] * 90
    censored[80] = True

    result = evaluate_series(
        values, ForecastModelCode.MOVING_AVERAGE_7D, date(2024, 1, 1), censored=censored
    )
    assert result is not None
    history = values[:76]
    expected_actual, expected_predicted = [], []
    for index in range(76, 90):
        prediction = sum(history[-7:]) / 7
        if not censored[index]:
            expected_actual.append(values[index])
            expected_predicted.append(prediction)
        history.append(values[index])
    assert result.observations == 13
    assert result.actual == pytest.approx(expected_actual)
    assert result.predicted == pytest.approx(expected_predicted)
    assert result.mae == pytest.approx(
        sum(abs(a - p) for a, p in zip(expected_actual, expected_predicted)) / 13
    )

    mostly_censored = [0.0] * 76 + [20.0] + [0.0] * 13
    one_scored_nonzero = [False] * 76 + [False] + [True] * 13
    assert evaluate_series(
        mostly_censored,
        ForecastModelCode.MOVING_AVERAGE_7D,
        date(2024, 1, 1),
        censored=one_scored_nonzero,
    ) is None


def test_forecast_after_stockout_is_higher_than_raw_ma7(db):
    today = date(2026, 10, 18)
    facility, medicine, _ = setup_pair(db, balance=Decimal("0"))
    end = today - timedelta(days=1)
    start = end - timedelta(days=89)
    add_tx(db, facility, medicine, start, InventoryTransactionType.RECEIPT, 850)
    for offset in range(90):
        quantity = 10 if offset <= 84 else 0
        add_tx(
            db, facility, medicine, start + timedelta(days=offset),
            InventoryTransactionType.CONSUMPTION, quantity,
        )
    db.commit()

    raw = build_daily_consumption(db, facility.id, medicine.id, start, end)
    raw_values = [value for _, value in raw]
    corrected = build_demand_series(db, facility.id, medicine.id, start, end)
    assert sum(corrected.censored) == 6
    assert sum(corrected.values[-7:]) / 7 == pytest.approx(10.0)
    assert sum(raw_values[-7:]) / 7 < 10.0

    run = generate_forecast(
        db,
        facility.id,
        medicine.id,
        ForecastModelCode.MOVING_AVERAGE_7D,
        7,
        90,
        as_of=today,
    )
    raw_forecast = _moving_average_predict(raw_values, 7)
    assert run.stockout_days_corrected == 6
    from app.models.core import ForecastPoint

    predicted = float(
        db.scalar(
            select(ForecastPoint.predicted_demand)
            .where(ForecastPoint.forecast_run_id == run.id)
            .order_by(ForecastPoint.target_date)
            .limit(1)
        )
    )
    assert predicted == pytest.approx(10.0)
    assert predicted > raw_forecast.predictions[0][1]


def test_forecast_api_returns_stockout_days_corrected_and_evaluation_saves_flags(db):
    today = date.today()
    facility, medicine, _ = setup_pair(db, balance=Decimal("0"))
    end = today - timedelta(days=1)
    start = end - timedelta(days=89)
    add_tx(db, facility, medicine, start, InventoryTransactionType.RECEIPT, 860)
    for offset in range(90):
        quantity = 10 if offset <= 85 else 0
        add_tx(
            db, facility, medicine, start + timedelta(days=offset),
            InventoryTransactionType.CONSUMPTION, quantity,
        )
    db.commit()

    response = create_forecast(
        ForecastGenerateRequest(
            facility_id=facility.id,
            medicine_id=medicine.id,
            model_code=ForecastModelCode.MOVING_AVERAGE_7D,
            horizon_days=14,
            lookback_days=90,
        ),
        db,
        None,
    )
    assert response.run.stockout_days_corrected == 5
    assert response.model_dump()["run"]["stockout_days_corrected"] == 5

    evaluation = evaluate_network(db, start=start, end=end)
    assert evaluation["context"]["version"] == "evaluation-1.1"
    saved_input = evaluation["context"]["inputs"][0]
    assert len(saved_input["censored"]) == len(saved_input["values"]) == 90
    assert sum(saved_input["censored"]) == 5
