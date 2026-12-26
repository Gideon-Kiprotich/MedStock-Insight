from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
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
    Role,
    RoleCode,
    User,
)
from app.schemas.transfers import TransferCreate
from app.services.redistribution import decide_recommendation, generate_recommendation
from app.services.transfer import cancel_transfer, create_transfer, dispatch_transfer

HORIZON = 14


def _add_forecast(db: Session, model: MLModelVersion, facility: Facility, medicine: Medicine) -> None:
    start = date.today()
    run = ForecastRun(
        facility_id=facility.id,
        medicine_id=medicine.id,
        model_version_id=model.id,
        forecast_start_date=start,
        horizon_days=HORIZON,
        training_start_date=start - timedelta(days=30),
        training_end_date=start - timedelta(days=1),
        data_points_used=30,
        status=ForecastRunStatus.COMPLETED,
    )
    db.add(run)
    db.flush()
    db.add_all(
        ForecastPoint(
            forecast_run_id=run.id,
            target_date=start + timedelta(days=offset),
            predicted_demand=Decimal("1.00"),
        )
        for offset in range(HORIZON)
    )


@pytest.fixture
def env():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        role = Role(code=RoleCode.SUPPLY_CHAIN_MANAGER, name="Supply Chain Manager")
        actor = User(
            email="manager@test.example",
            full_name="Synthetic Manager",
            password_hash="not-a-real-hash",
            role=role,
        )
        donor = Facility(code="DONOR", name="Donor", transfer_eligible=True)
        destination = Facility(code="DEST-1", name="Destination One", transfer_eligible=True)
        second_destination = Facility(code="DEST-2", name="Destination Two", transfer_eligible=True)
        upstream = Facility(code="UPSTREAM", name="Upstream", transfer_eligible=True)
        medicine = Medicine(code="PARA", generic_name="Paracetamol", unit_of_measure="unit")
        model = MLModelVersion(
            code=ForecastModelCode.MOVING_AVERAGE_7D,
            name="Moving Average",
            algorithm="Moving Average",
            version="1.0",
        )
        db.add_all([role, actor, donor, destination, second_destination, upstream, medicine, model])
        db.flush()

        facilities = [donor, destination, second_destination, upstream]
        for facility in facilities:
            db.add(
                FacilityMedicinePolicy(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    safety_stock=Decimal("10.00"),
                    reorder_point=Decimal("0.00"),
                    lead_time_days=0,
                )
            )
            db.add(
                InventoryBalance(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    quantity_on_hand=Decimal("54.00") if facility is donor else Decimal("0.00"),
                )
            )
            _add_forecast(db, model, facility, medicine)
        db.commit()
        yield SimpleNamespace(
            db=db,
            actor=actor,
            donor=donor,
            destination=destination,
            second_destination=second_destination,
            upstream=upstream,
            medicine=medicine,
        )


def _generate(env, destination: Facility) -> RedistributionRecommendation:
    return generate_recommendation(
        env.db,
        destination.id,
        env.medicine.id,
        HORIZON,
        env.actor.id,
    )


def test_second_generation_for_same_destination_is_rejected(env):
    recommendation = _generate(env, env.destination)
    assert recommendation.recommended_quantity == Decimal("24.00")

    with pytest.raises(HTTPException) as error:
        _generate(env, env.destination)
    assert error.value.status_code == 422
    assert error.value.detail == (
        "Destination has no calculated shortage for the planning horizon after open recommendations and transfers"
    )


def test_second_generation_after_dispatch_is_rejected(env):
    recommendation = _generate(env, env.destination)
    decide_recommendation(env.db, recommendation.id, True, env.actor.id, None)
    transfer = create_transfer(
        env.db,
        TransferCreate(recommendation_id=recommendation.id, quantity=Decimal("24.00")),
        env.actor,
    )
    dispatch_transfer(env.db, transfer.id, env.actor)

    with pytest.raises(HTTPException) as error:
        _generate(env, env.destination)
    assert error.value.status_code == 422


def test_second_destination_gets_only_remaining_donor_surplus(env):
    first = _generate(env, env.destination)
    assert first.recommended_quantity == Decimal("24.00")

    second = _generate(env, env.second_destination)
    assert second.source_facility_id == env.donor.id
    assert second.recommended_quantity == Decimal("6.00")


def test_partial_dispatch_counts_against_remaining_shortage(env):
    recommendation = _generate(env, env.destination)
    decide_recommendation(env.db, recommendation.id, True, env.actor.id, None)
    transfer = create_transfer(
        env.db,
        TransferCreate(recommendation_id=recommendation.id, quantity=Decimal("10.00")),
        env.actor,
    )
    dispatch_transfer(env.db, transfer.id, env.actor)

    next_recommendation = _generate(env, env.destination)
    assert next_recommendation.recommended_quantity == Decimal("14.00")


def test_cancelled_transfer_leaves_approved_recommendation_committed(env):
    recommendation = _generate(env, env.destination)
    decide_recommendation(env.db, recommendation.id, True, env.actor.id, None)
    transfer = create_transfer(
        env.db,
        TransferCreate(recommendation_id=recommendation.id, quantity=Decimal("24.00")),
        env.actor,
    )
    cancel_transfer(env.db, transfer.id, env.actor, reason="Synthetic cancellation")

    with pytest.raises(HTTPException) as error:
        _generate(env, env.destination)
    assert error.value.status_code == 422


@pytest.mark.parametrize("resolution", ["rejected", "expired"])
def test_rejected_or_expired_recommendation_releases_quantity(env, resolution):
    recommendation = _generate(env, env.destination)
    assert recommendation.recommended_quantity == Decimal("24.00")
    if resolution == "rejected":
        decide_recommendation(env.db, recommendation.id, False, env.actor.id, "Synthetic rejection")
    else:
        recommendation.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        env.db.commit()

    released = _generate(env, env.destination)
    assert released.recommended_quantity == Decimal("24.00")


def test_in_transit_transfer_into_donor_does_not_raise_surplus(env):
    now = datetime.now(timezone.utc)
    upstream_recommendation = RedistributionRecommendation(
        source_facility_id=env.upstream.id,
        destination_facility_id=env.donor.id,
        medicine_id=env.medicine.id,
        status=RedistributionRecommendationStatus.APPROVED,
        planning_horizon_days=HORIZON,
        source_surplus_units=Decimal("20.00"),
        destination_shortage_units=Decimal("20.00"),
        recommended_quantity=Decimal("20.00"),
        source_inventory_before=Decimal("20.00"),
        destination_inventory_before=Decimal("54.00"),
        source_safety_stock=Decimal("10.00"),
        destination_safety_stock=Decimal("10.00"),
        source_projected_end_inventory=Decimal("0.00"),
        destination_projected_end_inventory=Decimal("44.00"),
        constraint_results={},
        expires_at=now + timedelta(hours=24),
        created_by=env.actor.id,
    )
    env.db.add(upstream_recommendation)
    env.db.flush()
    env.db.add(
        RedistributionTransfer(
            recommendation_id=upstream_recommendation.id,
            source_facility_id=env.upstream.id,
            destination_facility_id=env.donor.id,
            medicine_id=env.medicine.id,
            quantity=Decimal("20.00"),
            status=RedistributionTransferStatus.IN_TRANSIT,
            approved_by=env.actor.id,
            approved_at=now,
            dispatched_by=env.actor.id,
            dispatched_at=now,
        )
    )
    env.db.commit()

    recommendation = _generate(env, env.destination)
    assert recommendation.source_surplus_units == Decimal("30.00")
    assert recommendation.recommended_quantity == Decimal("24.00")
