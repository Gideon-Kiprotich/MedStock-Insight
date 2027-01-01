from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    Medicine,
    MLModelVersion,
    RedistributionRecommendation,
    RedistributionRecommendationStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RiskLevel,
)
from app.schemas.transfers import TransferCreate
from app.services.redistribution import decide_recommendation, generate_recommendation
from app.services.risk import (
    CALCULATION_VERSION,
    TRANSFER_TRANSIT_DAYS,
    calculate_risk,
    generate_risk_assessment,
    get_transfer_schedules,
)
from app.services.transfer import create_transfer
from tests.redistribution_support import HORIZON
from tests.redistribution_support import env as _env  # noqa: F401


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def make_risk_env(
    db: Session,
    *,
    stock: str = "200",
    safety: str = "100",
    demand: str = "10",
    horizon: int = 14,
    start_offset: int = 1,
):
    today = date.today()
    facility = Facility(code="OT-F", name="Open Transfer Facility", is_active=True)
    other = Facility(code="OT-O", name="Other Facility", is_active=True)
    medicine = Medicine(code="OT-M", generic_name="Paracetamol", unit_of_measure="unit")
    model = MLModelVersion(
        code=ForecastModelCode.MOVING_AVERAGE_7D,
        name="Moving Average 7D",
        algorithm="Moving Average",
        version="1.0",
        is_active=True,
    )
    db.add_all([facility, other, medicine, model])
    db.flush()
    db.add_all(
        [
            FacilityMedicinePolicy(
                facility_id=facility.id,
                medicine_id=medicine.id,
                safety_stock=Decimal(safety),
                reorder_point=Decimal(safety),
                lead_time_days=3,
            ),
            InventoryBalance(
                facility_id=facility.id,
                medicine_id=medicine.id,
                quantity_on_hand=Decimal(stock),
            ),
        ]
    )
    start = today + timedelta(days=start_offset)
    run = ForecastRun(
        facility_id=facility.id,
        medicine_id=medicine.id,
        model_version_id=model.id,
        forecast_start_date=start,
        horizon_days=horizon,
        training_start_date=start - timedelta(days=30),
        training_end_date=start - timedelta(days=1),
        data_points_used=30,
        status=ForecastRunStatus.COMPLETED,
    )
    db.add(run)
    db.flush()
    for offset in range(horizon):
        db.add(
            ForecastPoint(
                forecast_run_id=run.id,
                target_date=start + timedelta(days=offset),
                predicted_demand=Decimal(demand),
            )
        )
    db.commit()
    return SimpleNamespace(
        db=db,
        today=today,
        facility=facility,
        other=other,
        medicine=medicine,
        run=run,
    )


def add_transfer(
    db: Session,
    *,
    source: Facility,
    destination: Facility,
    medicine: Medicine,
    quantity: str = "20",
    status: RedistributionTransferStatus,
    dispatched_at: datetime | None = None,
) -> RedistributionTransfer:
    now = datetime.now(timezone.utc)
    transfer = RedistributionTransfer(
        recommendation_id=uuid4(),
        source_facility_id=source.id,
        destination_facility_id=destination.id,
        medicine_id=medicine.id,
        quantity=Decimal(quantity),
        status=status,
        approved_by=uuid4(),
        approved_at=now,
        dispatched_at=dispatched_at if status == RedistributionTransferStatus.IN_TRANSIT else None,
    )
    db.add(transfer)
    db.commit()
    return transfer


@pytest.mark.parametrize(
    "status,expected_incoming",
    [
        (RedistributionTransferStatus.APPROVED, True),
        (RedistributionTransferStatus.IN_TRANSIT, True),
        (RedistributionTransferStatus.COMPLETED, False),
        (RedistributionTransferStatus.CANCELLED, False),
    ],
)
def test_transfer_status_for_destination(db, status, expected_incoming):
    env = make_risk_env(db)
    add_transfer(
        db,
        source=env.other,
        destination=env.facility,
        medicine=env.medicine,
        status=status,
        dispatched_at=datetime.now(timezone.utc),
    )
    incoming, outgoing = get_transfer_schedules(
        db,
        env.facility.id,
        env.medicine.id,
        env.today,
        env.today + timedelta(days=1),
        env.today + timedelta(days=14),
    )
    assert outgoing == []
    if expected_incoming:
        assert incoming == [(env.today + timedelta(days=TRANSFER_TRANSIT_DAYS), Decimal("20"))]
    else:
        assert incoming == []


@pytest.mark.parametrize(
    "status,expected_outgoing",
    [
        (RedistributionTransferStatus.APPROVED, True),
        (RedistributionTransferStatus.IN_TRANSIT, False),
        (RedistributionTransferStatus.COMPLETED, False),
        (RedistributionTransferStatus.CANCELLED, False),
    ],
)
def test_transfer_status_for_source(db, status, expected_outgoing):
    env = make_risk_env(db)
    add_transfer(
        db,
        source=env.facility,
        destination=env.other,
        medicine=env.medicine,
        status=status,
        dispatched_at=datetime.now(timezone.utc),
    )
    incoming, outgoing = get_transfer_schedules(
        db,
        env.facility.id,
        env.medicine.id,
        env.today,
        env.today + timedelta(days=1),
        env.today + timedelta(days=14),
    )
    assert incoming == []
    if expected_outgoing:
        assert outgoing == [(env.today + timedelta(days=1), Decimal("20"))]
    else:
        assert outgoing == []


def test_overdue_in_transit_arrives_tomorrow_and_clamps_to_forecast_start(db):
    env = make_risk_env(db)
    add_transfer(
        db,
        source=env.other,
        destination=env.facility,
        medicine=env.medicine,
        status=RedistributionTransferStatus.IN_TRANSIT,
        dispatched_at=datetime.now(timezone.utc) - timedelta(days=5),
    )
    incoming, outgoing = get_transfer_schedules(
        db,
        env.facility.id,
        env.medicine.id,
        env.today,
        env.today + timedelta(days=1),
        env.today + timedelta(days=14),
    )
    assert outgoing == []
    assert incoming == [(env.today + timedelta(days=1), Decimal("20"))]

    incoming, _ = get_transfer_schedules(
        db,
        env.facility.id,
        env.medicine.id,
        env.today,
        env.today + timedelta(days=5),
        env.today + timedelta(days=14),
    )
    assert incoming == [(env.today + timedelta(days=5), Decimal("20"))]


def test_transfer_arrival_beyond_horizon_is_not_counted(db):
    env = make_risk_env(db, stock="105", safety="100", demand="10", horizon=1)
    add_transfer(
        db,
        source=env.other,
        destination=env.facility,
        medicine=env.medicine,
        status=RedistributionTransferStatus.APPROVED,
    )
    incoming, outgoing = get_transfer_schedules(
        db,
        env.facility.id,
        env.medicine.id,
        env.today,
        env.today + timedelta(days=1),
        env.today + timedelta(days=1),
    )
    assert incoming == []
    assert outgoing == []

    assessment = generate_risk_assessment(
        db,
        env.facility.id,
        env.medicine.id,
        env.run.id,
        assessment_date=env.today,
    )
    assert assessment.transfer_in_quantity == Decimal("0")
    assert assessment.transfer_out_quantity == Decimal("0")
    assert assessment.days_to_breach == 1
    assert assessment.risk_level == RiskLevel.CRITICAL


def test_recommendations_without_transfers_are_not_counted(db):
    env = make_risk_env(db)
    now = datetime.now(timezone.utc)
    db.add(
        RedistributionRecommendation(
            source_facility_id=env.facility.id,
            destination_facility_id=env.other.id,
            medicine_id=env.medicine.id,
            status=RedistributionRecommendationStatus.APPROVED,
            planning_horizon_days=14,
            source_surplus_units=Decimal("60"),
            destination_shortage_units=Decimal("60"),
            recommended_quantity=Decimal("60"),
            source_inventory_before=Decimal("200"),
            destination_inventory_before=Decimal("0"),
            source_safety_stock=Decimal("100"),
            destination_safety_stock=Decimal("20"),
            source_projected_end_inventory=Decimal("140"),
            destination_projected_end_inventory=Decimal("60"),
            constraint_results={},
            expires_at=now + timedelta(hours=24),
            created_by=uuid4(),
        )
    )
    db.commit()
    assert get_transfer_schedules(
        db,
        env.facility.id,
        env.medicine.id,
        env.today,
        env.today + timedelta(days=1),
        env.today + timedelta(days=14),
    ) == ([], [])
    assessment = generate_risk_assessment(
        db, env.facility.id, env.medicine.id, env.run.id, assessment_date=env.today
    )
    assert assessment.transfer_in_quantity == Decimal("0")
    assert assessment.transfer_out_quantity == Decimal("0")
    assert assessment.days_to_breach == 10


def test_no_transfers_gives_unchanged_results_and_version_1_2(db):
    env = make_risk_env(db)
    assessment = generate_risk_assessment(
        db, env.facility.id, env.medicine.id, env.run.id, assessment_date=env.today
    )
    assert CALCULATION_VERSION == "1.3"
    assert assessment.calculation_version == "1.3"
    assert assessment.inventory_on_hand == Decimal("200")
    assert assessment.currently_out_of_stock is False
    assert assessment.days_to_breach == 10
    assert assessment.risk_level == RiskLevel.HIGH
    assert assessment.incoming_stock_quantity == Decimal("0")
    assert assessment.transfer_in_quantity == Decimal("0")
    assert assessment.transfer_out_quantity == Decimal("0")

    points = [(env.today + timedelta(days=i + 1), Decimal("10")) for i in range(10)]
    without = calculate_risk(
        assessment_date=env.today,
        inventory_on_hand=Decimal("200"),
        safety_stock=Decimal("100"),
        forecast_points=points,
    )
    with_empty = calculate_risk(
        assessment_date=env.today,
        inventory_on_hand=Decimal("200"),
        safety_stock=Decimal("100"),
        forecast_points=points,
        outgoing_schedule=[],
    )
    assert with_empty == without


def test_incoming_transfer_delays_or_removes_breach(db):
    env = make_risk_env(db, stock="150", safety="100", demand="10")
    add_transfer(
        db,
        source=env.other,
        destination=env.facility,
        medicine=env.medicine,
        quantity="100",
        status=RedistributionTransferStatus.APPROVED,
    )
    assessment = generate_risk_assessment(
        db, env.facility.id, env.medicine.id, env.run.id, assessment_date=env.today
    )
    assert assessment.days_to_breach is None
    assert assessment.projected_breach_date is None
    assert assessment.risk_level == RiskLevel.LOW
    assert assessment.transfer_in_quantity == Decimal("100")
    assert assessment.transfer_out_quantity == Decimal("0")
    assert assessment.incoming_stock_quantity == Decimal("0")


def test_outgoing_reservation_brings_breach_earlier_and_keeps_physical_stock(db):
    env = make_risk_env(db, stock="200", safety="100", demand="10")
    add_transfer(
        db,
        source=env.facility,
        destination=env.other,
        medicine=env.medicine,
        quantity="60",
        status=RedistributionTransferStatus.APPROVED,
    )
    assessment = generate_risk_assessment(
        db, env.facility.id, env.medicine.id, env.run.id, assessment_date=env.today
    )
    assert assessment.inventory_on_hand == Decimal("200")
    assert assessment.currently_out_of_stock is False
    assert assessment.days_to_breach == 4
    assert assessment.projected_breach_date == env.today + timedelta(days=4)
    assert assessment.risk_level == RiskLevel.CRITICAL
    assert assessment.transfer_in_quantity == Decimal("0")
    assert assessment.transfer_out_quantity == Decimal("60")
    assert assessment.incoming_stock_quantity == Decimal("0")


def test_in_transit_source_is_not_double_subtracted(db):
    env = make_risk_env(db, stock="200", safety="100", demand="10")
    add_transfer(
        db,
        source=env.facility,
        destination=env.other,
        medicine=env.medicine,
        quantity="60",
        status=RedistributionTransferStatus.IN_TRANSIT,
        dispatched_at=datetime.now(timezone.utc),
    )
    assessment = generate_risk_assessment(
        db, env.facility.id, env.medicine.id, env.run.id, assessment_date=env.today
    )
    assert assessment.inventory_on_hand == Decimal("200")
    assert assessment.days_to_breach == 10
    assert assessment.risk_level == RiskLevel.HIGH
    assert assessment.transfer_in_quantity == Decimal("0")
    assert assessment.transfer_out_quantity == Decimal("0")


def test_overdue_in_transit_destination_removes_breach(db):
    env = make_risk_env(db, stock="105", safety="100", demand="10")
    add_transfer(
        db,
        source=env.other,
        destination=env.facility,
        medicine=env.medicine,
        quantity="150",
        status=RedistributionTransferStatus.IN_TRANSIT,
        dispatched_at=datetime.now(timezone.utc) - timedelta(days=5),
    )
    assessment = generate_risk_assessment(
        db, env.facility.id, env.medicine.id, env.run.id, assessment_date=env.today
    )
    assert assessment.days_to_breach is None
    assert assessment.risk_level == RiskLevel.LOW
    assert assessment.transfer_in_quantity == Decimal("150")


def test_redistribution_output_still_counts_open_transfer_once(env):
    first = generate_recommendation(
        env.db, env.destination.id, env.medicine.id, HORIZON, env.actor.id
    )
    assert first.recommended_quantity == Decimal("24.00")
    decide_recommendation(env.db, first.id, True, env.actor.id, None)
    create_transfer(
        env.db,
        TransferCreate(recommendation_id=first.id, quantity=Decimal("10.00")),
        env.actor,
    )

    next_recommendation = generate_recommendation(
        env.db, env.destination.id, env.medicine.id, HORIZON, env.actor.id
    )
    assert next_recommendation.source_surplus_units == Decimal("20.00")
    assert next_recommendation.destination_shortage_units == Decimal("14.00")
    assert next_recommendation.recommended_quantity == Decimal("14.00")
