from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
)
from app.services.backtest import run_backtest

TODAY = date(2026, 6, 1)
D = TODAY - timedelta(days=7)
INCREASE_TYPES = {
    InventoryTransactionType.RECEIPT,
    InventoryTransactionType.ADJUSTMENT_IN,
    InventoryTransactionType.TRANSFER_IN,
}


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _add_tx(db, facility, medicine, day, kind, quantity):
    db.add(
        InventoryTransaction(
            facility_id=facility.id,
            medicine_id=medicine.id,
            transaction_type=kind,
            quantity=Decimal(str(quantity)),
            transaction_date=day,
            created_by=facility.id,
        )
    )


def _create_pair(
    db,
    *,
    suffix: str,
    events: list[tuple[date, InventoryTransactionType, object]],
    safety: str | int = 30,
    lead_time: int = 5,
    reorder_point: str | int = 0,
):
    facility = Facility(
        code=f"BF-{suffix}",
        name=f"Backtest Facility {suffix}",
        is_active=True,
    )
    medicine = Medicine(
        code=f"BM-{suffix}",
        generic_name=f"Medicine {suffix}",
        unit_of_measure="unit",
        is_active=True,
    )
    db.add_all([facility, medicine])
    db.flush()

    balance = Decimal("0")
    for day, kind, quantity in events:
        amount = Decimal(str(quantity))
        _add_tx(db, facility, medicine, day, kind, amount)
        balance += amount if kind in INCREASE_TYPES else -amount

    db.add(
        FacilityMedicinePolicy(
            facility_id=facility.id,
            medicine_id=medicine.id,
            safety_stock=Decimal(str(safety)),
            reorder_point=Decimal(str(reorder_point)),
            lead_time_days=lead_time,
        )
    )
    db.add(
        InventoryBalance(
            facility_id=facility.id,
            medicine_id=medicine.id,
            quantity_on_hand=balance,
        )
    )
    db.flush()
    return facility, medicine


def _hand_calculated_events(opening: str, truth_demands: list[int]):
    events = [(D - timedelta(days=90), InventoryTransactionType.RECEIPT, opening)]
    for offset in range(90):
        events.append(
            (
                D - timedelta(days=90) + timedelta(days=offset),
                InventoryTransactionType.CONSUMPTION,
                10,
            )
        )
    for offset, demand in enumerate(truth_demands):
        events.append(
            (
                D + timedelta(days=offset),
                InventoryTransactionType.CONSUMPTION,
                demand,
            )
        )
    return events


def test_hand_calculated_rop_rule_and_truth(db):
    facility, medicine = _create_pair(
        db,
        suffix="HAND",
        events=_hand_calculated_events("970", [8, 8, 8, 8, 8]),
        safety=30,
        lead_time=5,
        # Deliberately unrelated to the calculated reorder rule.
        reorder_point=1,
    )

    result = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop",),
        today=TODAY,
    )

    assert len(result.rows) == 1
    row = result.rows[0]
    assert row.facility_id == facility.id
    assert row.medicine_id == medicine.id
    assert row.as_of_date == D
    assert row.method == "rop"
    assert row.stock == pytest.approx(70.0)
    assert row.safety_stock == pytest.approx(30.0)
    assert row.already_below is False
    # Average corrected demand = 10; stock 70 <= 10 * 5 + 30 = 80.
    assert row.warned is True
    assert row.predicted_days_to_breach == 4
    # Projected stock ends at 70 - 10 * 5 = 20, 10 units below safety.
    assert row.predicted_shortage == pytest.approx(10.0)
    # Truth: 70 - 8, 16, 24, 32, 40 = 30 at day 5, exactly at safety stock.
    assert row.actual_breach is True
    assert row.actual_days_to_breach == 5
    assert row.actual_shortage == pytest.approx(0.0)


def test_changing_data_on_or_after_d_does_not_change_predictions_at_d(db):
    facility, medicine = _create_pair(
        db,
        suffix="LEAK",
        events=_hand_calculated_events("970", [8, 8, 8, 8, 8]),
        safety=30,
        lead_time=5,
    )
    before = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop", "ma7", "random_forest"),
        today=TODAY,
    )
    before_by_method = {row.method: row for row in before.rows}
    assert set(before_by_method) == {"rop", "ma7", "random_forest"}

    # Change data on and after d, keeping the maintained balance consistent
    # with the authoritative ledger.
    _add_tx(db, facility, medicine, D, InventoryTransactionType.RECEIPT, 500)
    _add_tx(db, facility, medicine, D, InventoryTransactionType.CONSUMPTION, 40)
    _add_tx(db, facility, medicine, D + timedelta(days=1), InventoryTransactionType.CONSUMPTION, 40)
    _add_tx(
        db,
        facility,
        medicine,
        D + timedelta(days=10),
        InventoryTransactionType.CONSUMPTION,
        100,
    )
    balance = db.scalar(
        select(InventoryBalance).where(
            InventoryBalance.facility_id == facility.id,
            InventoryBalance.medicine_id == medicine.id,
        )
    )
    balance.quantity_on_hand = Decimal("350")
    db.flush()

    after = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop", "ma7", "random_forest"),
        today=TODAY,
    )
    after_by_method = {row.method: row for row in after.rows}
    assert set(after_by_method) == set(before_by_method)
    for method in before_by_method:
        before_row = before_by_method[method]
        after_row = after_by_method[method]
        assert after_row.stock == pytest.approx(before_row.stock)
        assert after_row.already_below == before_row.already_below
        assert after_row.warned == before_row.warned
        assert after_row.predicted_days_to_breach == before_row.predicted_days_to_breach
        assert after_row.predicted_shortage == pytest.approx(before_row.predicted_shortage)


def test_censored_window_is_skipped_and_already_below_is_set(db):
    # Truth window: stock 20 -> consume 15 (stock 5), then consume 5 (stock 0,
    # a stockout/censored day). The whole series/date window must be skipped.
    _create_pair(
        db,
        suffix="CENSORED",
        events=_hand_calculated_events("920", [15, 5, 0, 0, 0]),
        safety=10,
        lead_time=5,
    )
    # Stock at d is 20 <= safety 30, so already_below is true.
    facility_below, medicine_below = _create_pair(
        db,
        suffix="BELOW",
        events=_hand_calculated_events("920", [1, 1, 1, 1, 1]),
        safety=30,
        lead_time=5,
    )

    result = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop", "ma7", "random_forest"),
        today=TODAY,
    )

    assert result.skipped_windows == 1
    assert result.skipped_censored_windows == 1
    assert {row.facility_id for row in result.rows} == {facility_below.id}
    assert {row.medicine_id for row in result.rows} == {medicine_below.id}
    assert len(result.rows) == 3
    for row in result.rows:
        assert row.as_of_date == D
        assert row.already_below is True
        assert row.warned is True
        assert row.actual_breach is True
        assert row.predicted_days_to_breach == 0
        assert row.actual_days_to_breach == 0


def test_all_methods_are_compared_on_identical_cases(db):
    today = date(2026, 7, 1)
    valid_start = today - timedelta(days=100)
    events = [(valid_start, InventoryTransactionType.RECEIPT, 2000)]
    for offset in range(100):
        events.append(
            (
                valid_start + timedelta(days=offset),
                InventoryTransactionType.CONSUMPTION,
                10,
            )
        )
    _create_pair(db, suffix="LONG", events=events, safety=50, lead_time=5)

    short_start = today - timedelta(days=50)
    short_events = [(short_start, InventoryTransactionType.RECEIPT, 700)]
    for offset in range(50):
        short_events.append(
            (
                short_start + timedelta(days=offset),
                InventoryTransactionType.CONSUMPTION,
                10,
            )
        )
    _create_pair(db, suffix="SHORT", events=short_events, safety=50, lead_time=5)
    db.flush()

    result = run_backtest(
        db,
        days=30,
        step=7,
        methods=("rop", "ma7", "random_forest"),
        today=today,
    )

    cases_by_method: dict[str, set[tuple]] = defaultdict(set)
    for row in result.rows:
        cases_by_method[row.method].add(
            (row.facility_id, row.medicine_id, row.as_of_date)
        )
    assert set(cases_by_method) == {"rop", "ma7", "random_forest"}
    assert cases_by_method["rop"] == cases_by_method["ma7"]
    assert cases_by_method["rop"] == cases_by_method["random_forest"]
    assert len(result.rows) == len(cases_by_method["rop"]) * 3
    assert result.skipped_insufficient_history > 0
    # Only the latest candidate date has a full 90-day history for the long
    # series; the short series is skipped for every date and method.
    assert {case[2] for case in cases_by_method["rop"]} == {today - timedelta(days=7)}


def test_same_seed_gives_same_sample(db):
    events = _hand_calculated_events("970", [8, 8, 8, 8, 8])
    for index in range(5):
        _create_pair(db, suffix=f"S{index}", events=events, safety=30, lead_time=5)
    db.flush()

    first = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop",),
        max_series=3,
        seed=1234,
        today=TODAY,
    )
    second = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop",),
        max_series=3,
        seed=1234,
        today=TODAY,
    )

    assert len(first.rows) == 3
    assert first.rows == second.rows
    assert len({row.facility_code for row in first.rows}) == 3


def test_database_is_unchanged_after_a_run(db):
    _create_pair(
        db,
        suffix="READONLY",
        events=_hand_calculated_events("970", [8, 8, 8, 8, 8]),
        safety=30,
        lead_time=5,
    )
    db.flush()

    def snapshot():
        data = {}
        for table in Base.metadata.sorted_tables:
            rows = db.execute(select(table)).all()
            data[table.name] = sorted(repr(tuple(row)) for row in rows)
        return data

    before = snapshot()
    result = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop", "ma7", "random_forest"),
        today=TODAY,
    )
    assert result.rows
    after = snapshot()

    assert after == before
    assert not db.new
    assert not db.dirty
    assert not db.deleted
