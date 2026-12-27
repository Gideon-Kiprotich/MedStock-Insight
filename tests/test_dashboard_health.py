import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    Facility,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    Medicine,
    RedistributionRecommendation,
    RedistributionRecommendationStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RiskAssessment,
    RiskLevel,
    Role,
    RoleCode,
    User,
)
from app.services.dashboard import get_dashboard_read_model


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _facility(code: str) -> Facility:
    return Facility(code=code, name=f"Facility {code}", is_active=True)


def _medicine(code: str = "MED-1") -> Medicine:
    return Medicine(code=code, generic_name="Paracetamol", unit_of_measure="unit", is_active=True)


def _assessment(
    db: Session,
    facility: Facility,
    medicine: Medicine,
    level: RiskLevel,
    *,
    out_of_stock: bool = False,
    inventory: Decimal = Decimal("50.00"),
) -> None:
    run = ForecastRun(
        facility_id=facility.id,
        medicine_id=medicine.id,
        model_version_id=uuid.uuid4(),
        forecast_start_date=date.today(),
        horizon_days=14,
        training_start_date=date.today() - timedelta(days=30),
        training_end_date=date.today(),
        data_points_used=30,
        status=ForecastRunStatus.COMPLETED,
    )
    db.add(run)
    db.flush()
    db.add(
        RiskAssessment(
            facility_id=facility.id,
            medicine_id=medicine.id,
            forecast_run_id=run.id,
            risk_level=level,
            currently_out_of_stock=out_of_stock,
            days_to_breach=0 if out_of_stock else 10,
            inventory_on_hand=inventory,
            safety_stock=Decimal("100.00"),
            reorder_point=Decimal("200.00"),
            forecast_horizon_days=14,
            calculation_version="risk-1.0",
        )
    )


def test_critical_stockout_is_only_stockout_and_critical_with_stock_is_at_risk(db):
    facilities = [_facility(f"F{i}") for i in range(1, 4)]
    medicine = _medicine()
    db.add_all([*facilities, medicine])
    db.flush()
    _assessment(
        db, facilities[0], medicine, RiskLevel.CRITICAL, out_of_stock=True, inventory=Decimal("0.00")
    )
    _assessment(
        db, facilities[1], medicine, RiskLevel.CRITICAL, out_of_stock=False, inventory=Decimal("20.00")
    )
    _assessment(
        db, facilities[2], medicine, RiskLevel.LOW, out_of_stock=False, inventory=Decimal("100.00")
    )
    db.commit()

    health = get_dashboard_read_model(db).summary.inventory_health
    assert (health.healthy_count, health.at_risk_count, health.stockout_count) == (1, 1, 1)


def test_three_low_assessments_across_facilities_are_three_healthy_pairs(db):
    facilities = [_facility(f"F{i}") for i in range(1, 4)]
    medicine = _medicine()
    db.add_all([*facilities, medicine])
    db.flush()
    for facility in facilities:
        _assessment(db, facility, medicine, RiskLevel.LOW, inventory=Decimal("100.00"))
    db.commit()

    health = get_dashboard_read_model(db).summary.inventory_health
    assert (health.healthy_count, health.at_risk_count, health.stockout_count) == (3, 0, 0)


def test_facility_with_critical_stockout_and_low_pair_counts_stockout_once(db):
    facility = _facility("F1")
    medicine_stockout = _medicine("MED-1")
    medicine_low = _medicine("MED-2")
    db.add_all([facility, medicine_stockout, medicine_low])
    db.flush()
    _assessment(
        db, facility, medicine_stockout, RiskLevel.CRITICAL, out_of_stock=True, inventory=Decimal("0.00")
    )
    _assessment(
        db, facility, medicine_low, RiskLevel.LOW, out_of_stock=False, inventory=Decimal("100.00")
    )
    db.commit()

    facility_summary = get_dashboard_read_model(db).facility_summaries[0]
    assert facility_summary.healthy_count == 1
    assert facility_summary.at_risk_count == 0
    assert facility_summary.stockout_count == 1


def test_balances_without_assessments_are_counted_as_not_assessed(db):
    facilities = [_facility("F1"), _facility("F2")]
    medicines = [_medicine("MED-1"), _medicine("MED-2")]
    db.add_all([*facilities, *medicines])
    db.flush()
    db.add_all(
        [
            InventoryBalance(
                facility_id=facilities[0].id,
                medicine_id=medicines[0].id,
                quantity_on_hand=Decimal("10.00"),
            ),
            InventoryBalance(
                facility_id=facilities[1].id,
                medicine_id=medicines[1].id,
                quantity_on_hand=Decimal("20.00"),
            ),
        ]
    )
    db.commit()

    health = get_dashboard_read_model(db).summary.inventory_health
    assert health.not_assessed_count == 2


def test_in_transit_count_is_independent_of_recent_limit_and_status_filter(db):
    role = Role(code=RoleCode.SUPPLY_CHAIN_MANAGER, name="Supply Chain Manager")
    user = User(
        email="dashboard@test.example",
        full_name="Dashboard User",
        password_hash="not-a-real-hash",
        role=role,
    )
    source = _facility("SRC")
    destination = _facility("DST")
    medicine = _medicine()
    db.add_all([role, user, source, destination, medicine])
    db.flush()
    now = datetime.now(timezone.utc)
    recommendation = RedistributionRecommendation(
        source_facility_id=source.id,
        destination_facility_id=destination.id,
        medicine_id=medicine.id,
        status=RedistributionRecommendationStatus.APPROVED,
        planning_horizon_days=14,
        source_surplus_units=Decimal("100.00"),
        destination_shortage_units=Decimal("100.00"),
        recommended_quantity=Decimal("100.00"),
        source_inventory_before=Decimal("500.00"),
        destination_inventory_before=Decimal("0.00"),
        source_safety_stock=Decimal("100.00"),
        destination_safety_stock=Decimal("100.00"),
        source_projected_end_inventory=Decimal("400.00"),
        destination_projected_end_inventory=Decimal("100.00"),
        constraint_results={"recommendation_feasible": True},
        expires_at=now + timedelta(hours=24),
        created_by=user.id,
    )
    db.add(recommendation)
    db.flush()
    for index in range(25):
        db.add(
            RedistributionTransfer(
                recommendation_id=recommendation.id,
                source_facility_id=source.id,
                destination_facility_id=destination.id,
                medicine_id=medicine.id,
                quantity=Decimal("1.00"),
                status=RedistributionTransferStatus.IN_TRANSIT,
                approved_by=user.id,
                approved_at=now + timedelta(seconds=index),
            )
        )
    db.commit()

    model = get_dashboard_read_model(db)
    assert model.summary.in_transit_transfer_count == 25
    facilities = {summary.facility_code: summary for summary in model.facility_summaries}
    assert facilities["SRC"].in_transit_transfers == 25
    assert facilities["DST"].in_transit_transfers == 25

    filtered = get_dashboard_read_model(
        db, transfer_status=RedistributionTransferStatus.COMPLETED
    )
    assert filtered.summary.in_transit_transfer_count == 25
    assert len(filtered.recent_transfers) == 0
