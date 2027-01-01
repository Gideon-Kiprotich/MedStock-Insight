"""Batch expiry, FEFO consumption, write-offs, transfers, and usable planning stock."""
import os
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import (
    Batch,
    BatchMovement,
    Facility,
    FacilityMedicinePolicy,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    MLModelVersion,
    RedistributionRecommendation,
    RedistributionRecommendationStatus,
    RedistributionTransferStatus,
    RiskLevel,
    Role,
    RoleCode,
    User,
)
from app.schemas.inventory import InventoryTransactionCreate
from app.schemas.ordering import PurchaseOrderCreate, PurchaseOrderReceive
from app.schemas.transfers import TransferCreate
from app.services.batches import expired_batch_quantity, usable_stock
from app.services.experiments import VERSION as SCENARIO_VERSION
from app.services.experiments import ScenarioParameters, capture_position, simulate
from app.services.inventory import record_inventory_transaction
from app.services.ordering import (
    create_purchase_order,
    receive_purchase_order,
    suggest_order_quantity,
)
from app.services.redistribution import (
    decide_recommendation,
    generate_recommendation,
    get_surplus_candidates,
)
from app.services.risk import CALCULATION_VERSION, generate_risk_assessment
from app.services.transfer import (
    complete_transfer,
    create_transfer,
    dispatch_transfer,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _actor(db: Session, role_code: RoleCode, facility: Facility | None = None) -> User:
    role = db.scalar(select(Role).where(Role.code == role_code))
    if role is None:
        role = Role(code=role_code, name=role_code.value)
        db.add(role)
        db.flush()
    user = User(
        email=f"{role_code.value.lower()}-{uuid4()}@batches.example",
        full_name=f"Synthetic {role_code.value}",
        password_hash="unused-test-hash",
        role_id=role.id,
        facility_id=facility.id if facility else None,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _facility(db: Session, code: str, name: str) -> Facility:
    facility = Facility(code=code, name=name, is_active=True, transfer_eligible=True)
    db.add(facility)
    db.flush()
    return facility


def _medicine(db: Session, code: str = "BATCH-MED") -> Medicine:
    medicine = Medicine(
        code=code,
        generic_name="Paracetamol",
        strength="500 mg",
        dosage_form="Tablet",
        unit_of_measure="tablet",
        is_active=True,
    )
    db.add(medicine)
    db.flush()
    return medicine


def _policy(
    db: Session,
    facility: Facility,
    medicine: Medicine,
    *,
    safety_stock: Decimal = Decimal("0"),
    lead_time_days: int = 0,
) -> FacilityMedicinePolicy:
    policy = FacilityMedicinePolicy(
        facility_id=facility.id,
        medicine_id=medicine.id,
        safety_stock=safety_stock,
        reorder_point=safety_stock,
        lead_time_days=lead_time_days,
    )
    db.add(policy)
    db.flush()
    return policy


def _balance(
    db: Session, facility: Facility, medicine: Medicine, quantity: Decimal
) -> InventoryBalance:
    balance = InventoryBalance(
        facility_id=facility.id,
        medicine_id=medicine.id,
        quantity_on_hand=quantity,
    )
    db.add(balance)
    db.flush()
    return balance


def _forecast(
    db: Session,
    facility: Facility,
    medicine: Medicine,
    *,
    daily: Decimal,
    days: int = 14,
    today: date | None = None,
) -> ForecastRun:
    today = today or date.today()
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
        db.add(model)
        db.flush()
    run = ForecastRun(
        facility_id=facility.id,
        medicine_id=medicine.id,
        model_version_id=model.id,
        forecast_start_date=today + timedelta(days=1),
        horizon_days=days,
        training_start_date=today - timedelta(days=30),
        training_end_date=today,
        data_points_used=30,
        status=ForecastRunStatus.COMPLETED,
    )
    db.add(run)
    db.flush()
    for offset in range(days):
        db.add(
            ForecastPoint(
                forecast_run_id=run.id,
                target_date=today + timedelta(days=1 + offset),
                predicted_demand=daily,
            )
        )
    db.flush()
    return run


def _record(
    db: Session,
    actor: User,
    facility: Facility,
    medicine: Medicine,
    kind: InventoryTransactionType,
    quantity,
    *,
    batch_id=None,
    batch_number: str | None = None,
    expiry_date: date | None = None,
    today: date | None = None,
) -> InventoryTransaction:
    payload = {
        "facility_id": facility.id,
        "medicine_id": medicine.id,
        "transaction_type": kind,
        "quantity": Decimal(str(quantity)),
        "transaction_date": today or date.today(),
        "reference_number": f"TEST-{uuid4().hex[:8]}",
        "batch_id": batch_id,
        "batch_number": batch_number,
        "expiry_date": expiry_date,
    }
    return record_inventory_transaction(
        db, InventoryTransactionCreate(**payload), actor
    )


def _approved_recommendation(
    db: Session,
    source: Facility,
    destination: Facility,
    medicine: Medicine,
    actor: User,
    *,
    quantity: Decimal,
) -> RedistributionRecommendation:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    recommendation = RedistributionRecommendation(
        source_facility_id=source.id,
        destination_facility_id=destination.id,
        medicine_id=medicine.id,
        status=RedistributionRecommendationStatus.APPROVED,
        planning_horizon_days=14,
        source_surplus_units=quantity,
        destination_shortage_units=quantity,
        recommended_quantity=quantity,
        source_inventory_before=Decimal("100"),
        destination_inventory_before=Decimal("0"),
        source_safety_stock=Decimal("0"),
        destination_safety_stock=Decimal("0"),
        source_projected_end_inventory=Decimal("0"),
        destination_projected_end_inventory=Decimal("0"),
        constraint_results={"recommendation_feasible": True},
        expires_at=now + timedelta(hours=24),
        created_by=actor.id,
        reviewed_by=actor.id,
        reviewed_at=now,
    )
    db.add(recommendation)
    db.commit()
    db.refresh(recommendation)
    return recommendation


def test_fefo_consumes_earliest_expiring_batches_then_unbatched(db):
    facility = _facility(db, "FEFO-F", "FEFO Facility")
    medicine = _medicine(db)
    admin = _actor(db, RoleCode.ADMINISTRATOR, facility)
    today = date.today()

    _record(
        db, admin, facility, medicine, InventoryTransactionType.RECEIPT, "30",
        batch_number="LATE", expiry_date=today + timedelta(days=60),
    )
    _record(
        db, admin, facility, medicine, InventoryTransactionType.RECEIPT, "20",
        batch_number="EARLY", expiry_date=today + timedelta(days=10),
    )
    _record(db, admin, facility, medicine, InventoryTransactionType.RECEIPT, "50")

    consumption = _record(
        db, admin, facility, medicine, InventoryTransactionType.CONSUMPTION, "55"
    )
    db.expire_all()
    batches = {
        batch.batch_number: Decimal(batch.quantity)
        for batch in db.scalars(select(Batch)).all()
    }
    assert batches == {"EARLY": Decimal("0"), "LATE": Decimal("0")}
    balance = db.scalar(select(InventoryBalance))
    assert Decimal(balance.quantity_on_hand) == Decimal("45")

    movements = db.scalars(
        select(BatchMovement).where(BatchMovement.transaction_id == consumption.id)
    ).all()
    movement_by_batch = {
        db.get(Batch, movement.batch_id).batch_number: Decimal(movement.quantity)
        for movement in movements
    }
    assert movement_by_batch == {
        "EARLY": Decimal("-20"),
        "LATE": Decimal("-30"),
    }

    # The remaining consumption comes from unbatched stock, not negative batches.
    _record(
        db, admin, facility, medicine, InventoryTransactionType.CONSUMPTION, "10"
    )
    db.expire_all()
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("35")
    assert Decimal(
        db.scalar(
            select(Batch.quantity).where(Batch.batch_number == "EARLY")
        )
    ) == Decimal("0")
    assert Decimal(
        db.scalar(
            select(Batch.quantity).where(Batch.batch_number == "LATE")
        )
    ) == Decimal("0")


def test_expired_stock_is_blocked_and_never_consumed(db):
    facility = _facility(db, "EXP-F", "Expired Facility")
    medicine = _medicine(db)
    admin = _actor(db, RoleCode.ADMINISTRATOR, facility)
    today = date.today()
    _balance(db, facility, medicine, Decimal("100"))
    db.add_all(
        [
            Batch(
                facility_id=facility.id,
                medicine_id=medicine.id,
                batch_number="EXPIRED",
                expiry_date=today - timedelta(days=1),
                quantity=Decimal("60"),
            ),
            Batch(
                facility_id=facility.id,
                medicine_id=medicine.id,
                batch_number="VALID",
                expiry_date=today + timedelta(days=10),
                quantity=Decimal("20"),
            ),
        ]
    )
    db.commit()

    assert expired_batch_quantity(db, facility.id, medicine.id, today) == Decimal("60")
    assert usable_stock(db, facility.id, medicine.id, today) == Decimal("40")

    with pytest.raises(HTTPException) as error:
        _record(
            db, admin, facility, medicine, InventoryTransactionType.CONSUMPTION, "41"
        )
    assert error.value.status_code == 409
    db.expire_all()
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("100")
    assert db.scalars(select(InventoryTransaction)).all() == []
    assert db.scalars(select(BatchMovement)).all() == []

    consumption = _record(
        db, admin, facility, medicine, InventoryTransactionType.CONSUMPTION, "25"
    )
    db.expire_all()
    expired_batch = db.scalar(select(Batch).where(Batch.batch_number == "EXPIRED"))
    valid_batch = db.scalar(select(Batch).where(Batch.batch_number == "VALID"))
    assert Decimal(expired_batch.quantity) == Decimal("60")
    assert Decimal(valid_batch.quantity) == Decimal("0")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("75")
    assert usable_stock(db, facility.id, medicine.id, today) == Decimal("15")
    movements = db.scalars(
        select(BatchMovement).where(BatchMovement.transaction_id == consumption.id)
    ).all()
    assert len(movements) == 1
    assert movements[0].batch_id == valid_batch.id
    assert Decimal(movements[0].quantity) == Decimal("-20")

    with pytest.raises(HTTPException) as error:
        _record(
            db, admin, facility, medicine, InventoryTransactionType.CONSUMPTION, "16"
        )
    assert error.value.status_code == 409


def test_write_off_adjustment_out_with_batch_id_removes_expired_or_valid_batch(db):
    facility = _facility(db, "WO-F", "Write-off Facility")
    medicine = _medicine(db)
    admin = _actor(db, RoleCode.ADMINISTRATOR, facility)
    today = date.today()
    _balance(db, facility, medicine, Decimal("100"))
    expired_batch = Batch(
        facility_id=facility.id,
        medicine_id=medicine.id,
        batch_number="EXPIRED",
        expiry_date=today - timedelta(days=2),
        quantity=Decimal("60"),
    )
    valid_batch = Batch(
        facility_id=facility.id,
        medicine_id=medicine.id,
        batch_number="VALID",
        expiry_date=today + timedelta(days=20),
        quantity=Decimal("20"),
    )
    db.add_all([expired_batch, valid_batch])
    db.commit()

    write_off = _record(
        db,
        admin,
        facility,
        medicine,
        InventoryTransactionType.ADJUSTMENT_OUT,
        "25",
        batch_id=expired_batch.id,
    )
    db.expire_all()
    expired_batch = db.get(Batch, expired_batch.id)
    assert Decimal(expired_batch.quantity) == Decimal("35")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("75")
    assert expired_batch_quantity(db, facility.id, medicine.id, today) == Decimal("35")
    assert usable_stock(db, facility.id, medicine.id, today) == Decimal("40")
    movements = db.scalars(
        select(BatchMovement).where(BatchMovement.transaction_id == write_off.id)
    ).all()
    assert len(movements) == 1
    assert movements[0].batch_id == expired_batch.id
    assert Decimal(movements[0].quantity) == Decimal("-25")

    with pytest.raises(HTTPException) as error:
        _record(
            db,
            admin,
            facility,
            medicine,
            InventoryTransactionType.ADJUSTMENT_OUT,
            "36",
            batch_id=expired_batch.id,
        )
    assert error.value.status_code == 409
    db.expire_all()
    assert Decimal(db.scalar(select(Batch.quantity).where(Batch.id == expired_batch.id))) == Decimal("35")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("75")

    _record(
        db,
        admin,
        facility,
        medicine,
        InventoryTransactionType.ADJUSTMENT_OUT,
        "20",
        batch_id=valid_batch.id,
    )
    db.expire_all()
    assert Decimal(db.scalar(select(Batch.quantity).where(Batch.id == valid_batch.id))) == Decimal("0")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("55")


def test_manual_receipt_validates_batches_and_accumulates_same_batch(db):
    facility = _facility(db, "REC-F", "Receipt Facility")
    medicine = _medicine(db)
    admin = _actor(db, RoleCode.ADMINISTRATOR, facility)
    today = date.today()

    first = _record(
        db, admin, facility, medicine, InventoryTransactionType.RECEIPT, "10",
        batch_number="B-100", expiry_date=today + timedelta(days=30),
    )
    second = _record(
        db, admin, facility, medicine, InventoryTransactionType.RECEIPT, "5",
        batch_number=" B-100 ", expiry_date=today + timedelta(days=30),
    )
    db.expire_all()
    batch = db.scalar(select(Batch).where(Batch.batch_number == "B-100"))
    assert Decimal(batch.quantity) == Decimal("15")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("15")
    movements = db.scalars(select(BatchMovement).order_by(BatchMovement.created_at)).all()
    assert {movement.transaction_id for movement in movements} == {first.id, second.id}
    assert sum((Decimal(movement.quantity) for movement in movements), Decimal("0")) == Decimal("15")

    with pytest.raises(HTTPException) as error:
        _record(
            db, admin, facility, medicine, InventoryTransactionType.RECEIPT, "3",
            batch_number="B-100", expiry_date=today + timedelta(days=60),
        )
    assert error.value.status_code == 409
    db.expire_all()
    assert Decimal(db.scalar(select(Batch.quantity).where(Batch.batch_number == "B-100"))) == Decimal("15")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("15")

    with pytest.raises(HTTPException) as error:
        _record(
            db, admin, facility, medicine, InventoryTransactionType.RECEIPT, "4",
            batch_number="B-EXPIRED", expiry_date=today - timedelta(days=1),
        )
    assert error.value.status_code == 422
    db.expire_all()
    assert db.scalar(select(Batch).where(Batch.batch_number == "B-EXPIRED")) is None
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("15")
    assert len(db.scalars(select(InventoryTransaction)).all()) == 2

    base = {
        "facility_id": facility.id,
        "medicine_id": medicine.id,
        "transaction_type": InventoryTransactionType.RECEIPT,
        "quantity": Decimal("1"),
        "transaction_date": today,
    }
    with pytest.raises(ValidationError):
        InventoryTransactionCreate(**base, batch_number="ONLY-NUMBER")
    with pytest.raises(ValidationError):
        InventoryTransactionCreate(**base, expiry_date=today + timedelta(days=5))


def test_purchase_order_receipt_carries_batch_and_rejects_expired_or_conflicting_batch(db):
    facility = _facility(db, "PO-BATCH-F", "PO Batch Facility")
    medicine = _medicine(db)
    manager = _actor(db, RoleCode.SUPPLY_CHAIN_MANAGER, facility)
    today = date.today()
    order = create_purchase_order(
        db,
        PurchaseOrderCreate(
            facility_id=facility.id,
            medicine_id=medicine.id,
            supplier_name="Synthetic Supplier",
            quantity=Decimal("10"),
            reference_number="PO-BATCH-1",
            expected_delivery_date=today + timedelta(days=1),
        ),
        manager,
    )

    receive_purchase_order(
        db,
        order.id,
        PurchaseOrderReceive(
            quantity=Decimal("4"),
            received_date=today,
            client_request_key="po-batch-1",
            batch_number="PO-B-1",
            expiry_date=today + timedelta(days=30),
        ),
        manager,
    )
    receive_purchase_order(
        db,
        order.id,
        PurchaseOrderReceive(
            quantity=Decimal("6"),
            received_date=today,
            client_request_key="po-batch-2",
            batch_number="PO-B-1",
            expiry_date=today + timedelta(days=30),
        ),
        manager,
    )
    # Idempotent retry must not duplicate stock, batch quantity, or movement.
    receive_purchase_order(
        db,
        order.id,
        PurchaseOrderReceive(
            quantity=Decimal("6"),
            received_date=today,
            client_request_key="po-batch-2",
            batch_number="PO-B-1",
            expiry_date=today + timedelta(days=30),
        ),
        manager,
    )
    db.expire_all()
    batch = db.scalar(select(Batch).where(Batch.batch_number == "PO-B-1"))
    assert Decimal(batch.quantity) == Decimal("10")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("10")
    assert len(db.scalars(select(BatchMovement)).all()) == 2

    other_order = create_purchase_order(
        db,
        PurchaseOrderCreate(
            facility_id=facility.id,
            medicine_id=medicine.id,
            supplier_name="Synthetic Supplier",
            quantity=Decimal("5"),
            reference_number="PO-BATCH-2",
            expected_delivery_date=today + timedelta(days=1),
        ),
        manager,
    )
    with pytest.raises(HTTPException) as error:
        receive_purchase_order(
            db,
            other_order.id,
            PurchaseOrderReceive(
                quantity=Decimal("5"),
                received_date=today,
                client_request_key="po-batch-expired",
                batch_number="PO-B-EXPIRED",
                expiry_date=today - timedelta(days=1),
            ),
            manager,
        )
    assert error.value.status_code == 422

    with pytest.raises(HTTPException) as error:
        receive_purchase_order(
            db,
            other_order.id,
            PurchaseOrderReceive(
                quantity=Decimal("5"),
                received_date=today,
                client_request_key="po-batch-conflict",
                batch_number="PO-B-1",
                expiry_date=today + timedelta(days=90),
            ),
            manager,
        )
    assert error.value.status_code == 409
    db.expire_all()
    assert db.scalar(select(Batch).where(Batch.batch_number == "PO-B-EXPIRED")) is None
    assert Decimal(db.scalar(select(Batch.quantity).where(Batch.batch_number == "PO-B-1"))) == Decimal("10")
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand))) == Decimal("10")
    assert len(db.scalars(select(InventoryTransaction)).all()) == 2
    assert len(db.scalars(select(BatchMovement)).all()) == 2

    with pytest.raises(ValidationError):
        PurchaseOrderReceive(
            quantity=Decimal("1"),
            received_date=today,
            client_request_key="only-expiry",
            expiry_date=today + timedelta(days=5),
        )


def test_transfer_preserves_multiple_batches_and_expiry_at_destination(db):
    source = _facility(db, "MULTI-SRC", "Multi Source")
    destination = _facility(db, "MULTI-DST", "Multi Destination")
    medicine = _medicine(db)
    manager = _actor(db, RoleCode.SUPPLY_CHAIN_MANAGER, source)
    today = date.today()
    _policy(db, source, medicine)
    _policy(db, destination, medicine)
    _balance(db, source, medicine, Decimal("100"))
    _balance(db, destination, medicine, Decimal("0"))
    db.add_all(
        [
            Batch(
                facility_id=source.id,
                medicine_id=medicine.id,
                batch_number="EARLY",
                expiry_date=today + timedelta(days=5),
                quantity=Decimal("30"),
            ),
            Batch(
                facility_id=source.id,
                medicine_id=medicine.id,
                batch_number="LATE",
                expiry_date=today + timedelta(days=30),
                quantity=Decimal("20"),
            ),
        ]
    )
    db.commit()
    recommendation = _approved_recommendation(
        db, source, destination, medicine, manager, quantity=Decimal("55")
    )

    transfer = create_transfer(
        db,
        TransferCreate(recommendation_id=recommendation.id, quantity=Decimal("55")),
        manager,
    )
    dispatch_transfer(db, transfer.id, manager)
    db.expire_all()
    source_batches = {
        row.batch_number: Decimal(row.quantity)
        for row in db.scalars(select(Batch).where(Batch.facility_id == source.id)).all()
    }
    assert source_batches == {"EARLY": Decimal("0"), "LATE": Decimal("0")}
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand).where(InventoryBalance.facility_id == source.id))) == Decimal("45")
    out_tx = db.scalar(
        select(InventoryTransaction).where(
            InventoryTransaction.reference_number == f"TRANSFER-OUT-{transfer.id}"
        )
    )
    out_movements = db.scalars(
        select(BatchMovement).where(BatchMovement.transaction_id == out_tx.id)
    ).all()
    assert sorted(Decimal(m.quantity) for m in out_movements) == [
        Decimal("-30"),
        Decimal("-20"),
    ]

    completed = complete_transfer(db, transfer.id, manager)
    assert completed.status == RedistributionTransferStatus.COMPLETED
    db.expire_all()
    destination_batches = {
        row.batch_number: (row.expiry_date, Decimal(row.quantity))
        for row in db.scalars(select(Batch).where(Batch.facility_id == destination.id)).all()
    }
    assert destination_batches == {
        "EARLY": (today + timedelta(days=5), Decimal("30")),
        "LATE": (today + timedelta(days=30), Decimal("20")),
    }
    assert Decimal(
        db.scalar(
            select(InventoryBalance.quantity_on_hand).where(
                InventoryBalance.facility_id == destination.id
            )
        )
    ) == Decimal("55")
    in_tx = db.scalar(
        select(InventoryTransaction).where(
            InventoryTransaction.reference_number == f"TRANSFER-IN-{transfer.id}"
        )
    )
    in_movements = db.scalars(
        select(BatchMovement).where(BatchMovement.transaction_id == in_tx.id)
    ).all()
    assert sorted(Decimal(m.quantity) for m in in_movements) == [
        Decimal("20"),
        Decimal("30"),
    ]


def test_transfer_with_chosen_batch_id_only_moves_that_batch(db):
    source = _facility(db, "CHOSEN-SRC", "Chosen Source")
    destination = _facility(db, "CHOSEN-DST", "Chosen Destination")
    medicine = _medicine(db)
    manager = _actor(db, RoleCode.SUPPLY_CHAIN_MANAGER, source)
    today = date.today()
    _policy(db, source, medicine)
    _policy(db, destination, medicine)
    _balance(db, source, medicine, Decimal("100"))
    _balance(db, destination, medicine, Decimal("0"))
    early = Batch(
        facility_id=source.id,
        medicine_id=medicine.id,
        batch_number="EARLY",
        expiry_date=today + timedelta(days=5),
        quantity=Decimal("30"),
    )
    chosen = Batch(
        facility_id=source.id,
        medicine_id=medicine.id,
        batch_number="CHOSEN",
        expiry_date=today + timedelta(days=30),
        quantity=Decimal("30"),
    )
    db.add_all([early, chosen])
    db.commit()
    recommendation = _approved_recommendation(
        db, source, destination, medicine, manager, quantity=Decimal("10")
    )
    transfer = create_transfer(
        db,
        TransferCreate(
            recommendation_id=recommendation.id,
            batch_id=chosen.id,
            quantity=Decimal("10"),
        ),
        manager,
    )
    dispatch_transfer(db, transfer.id, manager)
    complete_transfer(db, transfer.id, manager)
    db.expire_all()
    assert Decimal(db.scalar(select(Batch.quantity).where(Batch.id == early.id))) == Decimal("30")
    assert Decimal(db.scalar(select(Batch.quantity).where(Batch.id == chosen.id))) == Decimal("20")
    destination_batch = db.scalar(
        select(Batch).where(
            Batch.facility_id == destination.id,
            Batch.batch_number == "CHOSEN",
        )
    )
    assert destination_batch is not None
    assert Decimal(destination_batch.quantity) == Decimal("10")
    assert destination_batch.expiry_date == today + timedelta(days=30)


def test_complete_transfer_rolls_back_on_destination_batch_expiry_conflict(db):
    source = _facility(db, "CONFLICT-SRC", "Conflict Source")
    destination = _facility(db, "CONFLICT-DST", "Conflict Destination")
    medicine = _medicine(db)
    manager = _actor(db, RoleCode.SUPPLY_CHAIN_MANAGER, source)
    today = date.today()
    _policy(db, source, medicine)
    _policy(db, destination, medicine)
    _balance(db, source, medicine, Decimal("20"))
    _balance(db, destination, medicine, Decimal("5"))
    db.add_all(
        [
            Batch(
                facility_id=source.id,
                medicine_id=medicine.id,
                batch_number="SHARED",
                expiry_date=today + timedelta(days=30),
                quantity=Decimal("20"),
            ),
            Batch(
                facility_id=destination.id,
                medicine_id=medicine.id,
                batch_number="SHARED",
                expiry_date=today + timedelta(days=90),
                quantity=Decimal("5"),
            ),
        ]
    )
    db.commit()
    recommendation = _approved_recommendation(
        db, source, destination, medicine, manager, quantity=Decimal("10")
    )
    transfer = create_transfer(
        db,
        TransferCreate(recommendation_id=recommendation.id, quantity=Decimal("10")),
        manager,
    )
    dispatch_transfer(db, transfer.id, manager)

    with pytest.raises(HTTPException) as error:
        complete_transfer(db, transfer.id, manager)
    assert error.value.status_code == 409
    db.expire_all()
    assert Decimal(db.scalar(select(InventoryBalance.quantity_on_hand).where(InventoryBalance.facility_id == destination.id))) == Decimal("5")
    assert Decimal(db.scalar(select(Batch.quantity).where(Batch.facility_id == destination.id))) == Decimal("5")
    assert db.scalars(
        select(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.TRANSFER_IN
        )
    ).all() == []
    assert db.scalars(
        select(BatchMovement).where(
            BatchMovement.transaction_id.in_(
                select(InventoryTransaction.id).where(
                    InventoryTransaction.transaction_type == InventoryTransactionType.TRANSFER_IN
                )
            )
        )
    ).all() == []
    refreshed = db.get(type(transfer), transfer.id)
    assert refreshed.status == RedistributionTransferStatus.IN_TRANSIT


def test_planning_uses_usable_stock_in_risk_redistribution_suggestion_and_scenario(db):
    today = date.today()
    risk_facility = _facility(db, "PLAN-RISK", "Planning Risk Facility")
    medicine = _medicine(db, "PLAN-MED")
    admin = _actor(db, RoleCode.ADMINISTRATOR, risk_facility)
    _balance(db, risk_facility, medicine, Decimal("100"))
    _policy(db, risk_facility, medicine, safety_stock=Decimal("20"))
    _forecast(db, risk_facility, medicine, daily=Decimal("10"), today=today)
    db.add(
        Batch(
            facility_id=risk_facility.id,
            medicine_id=medicine.id,
            batch_number="PLAN-EXPIRED",
            expiry_date=today - timedelta(days=1),
            quantity=Decimal("60"),
        )
    )
    db.commit()

    assessment = generate_risk_assessment(
        db, risk_facility.id, medicine.id, assessment_date=today
    )
    assert CALCULATION_VERSION == "1.3"
    assert assessment.calculation_version == "1.3"
    assert Decimal(assessment.inventory_on_hand) == Decimal("100")
    assert Decimal(assessment.expired_quantity) == Decimal("60")
    assert assessment.days_to_breach == 2
    assert assessment.projected_breach_date == today + timedelta(days=2)
    assert assessment.risk_level == RiskLevel.CRITICAL

    suggestion = suggest_order_quantity(
        db, risk_facility.id, medicine.id, today=today
    )
    assert Decimal(suggestion.inventory_on_hand) == Decimal("40")
    assert Decimal(suggestion.on_hand) == Decimal("40")
    assert Decimal(suggestion.suggested_quantity) == Decimal("120")

    snapshot = capture_position(db, risk_facility, medicine.id, 14, today)
    assert snapshot["stock"] == "40"
    assert SCENARIO_VERSION == "scenario-1.3"

    source = _facility(db, "PLAN-SRC", "Planning Source")
    destination = _facility(db, "PLAN-DST", "Planning Destination")
    source_medicine = _medicine(db, "PLAN-MED-2")
    _balance(db, source, source_medicine, Decimal("100"))
    _policy(db, source, source_medicine, safety_stock=Decimal("20"))
    _forecast(db, source, source_medicine, daily=Decimal("0"), today=today)
    db.add(
        Batch(
            facility_id=source.id,
            medicine_id=source_medicine.id,
            batch_number="SOURCE-EXPIRED",
            expiry_date=today - timedelta(days=1),
            quantity=Decimal("60"),
        )
    )
    _balance(db, destination, source_medicine, Decimal("0"))
    _policy(db, destination, source_medicine, safety_stock=Decimal("20"))
    _forecast(db, destination, source_medicine, daily=Decimal("10"), today=today)
    db.commit()

    candidates = get_surplus_candidates(db, source_medicine.id, 14)
    source_position = next(
        candidate for candidate in candidates if candidate.facility_id == source.id
    )
    assert Decimal(source_position.current_inventory) == Decimal("40")
    assert Decimal(source_position.available_surplus) == Decimal("20")

    recommendation = generate_recommendation(
        db,
        destination_facility_id=destination.id,
        medicine_id=source_medicine.id,
        planning_horizon_days=14,
        created_by=admin.id,
    )
    assert recommendation.source_facility_id == source.id
    assert Decimal(recommendation.source_inventory_before) == Decimal("40")
    assert Decimal(recommendation.recommended_quantity) == Decimal("20")

    # Making more stock expired invalidates approval using usable stock.
    db.add(
        Batch(
            facility_id=source.id,
            medicine_id=source_medicine.id,
            batch_number="SOURCE-EXPIRED-2",
            expiry_date=today - timedelta(days=1),
            quantity=Decimal("30"),
        )
    )
    db.commit()
    with pytest.raises(HTTPException) as error:
        decide_recommendation(
            db,
            recommendation.id,
            approved=True,
            reviewer_id=admin.id,
            note="stale by expiry",
        )
    assert error.value.status_code == 409

    scenario_facility = _facility(db, "PLAN-SCEN", "Planning Scenario Facility")
    _balance(db, scenario_facility, medicine, Decimal("100"))
    _policy(db, scenario_facility, medicine, safety_stock=Decimal("20"))
    _forecast(db, scenario_facility, medicine, daily=Decimal("10"), today=today)
    db.add(
        Batch(
            facility_id=scenario_facility.id,
            medicine_id=medicine.id,
            batch_number="SCEN-EXPIRED",
            expiry_date=today - timedelta(days=1),
            quantity=Decimal("60"),
        )
    )
    db.commit()
    scenario = __import__(
        "app.services.experiments", fromlist=["create_scenario"]
    ).create_scenario(
        db,
        ScenarioParameters(
            facility_id=scenario_facility.id,
            medicine_id=medicine.id,
            horizon_days=14,
        ),
        admin.id,
    )
    record = db.get(
        __import__("app.models.core", fromlist=["AnalyticalExperiment"]).AnalyticalExperiment,
        scenario["id"],
    )
    assert record.context["destination"]["stock"] == "40"
    assert record.context["version"] == "scenario-1.3"
    assert Decimal(str(scenario["baseline"]["current_stock"])) == Decimal("40")
    assert simulate(record.context, record.parameters) == record.result


def test_old_saved_scenarios_replay_unchanged():
    context = {
        "version": "scenario-1.2",
        "assessment_date": "2026-10-02",
        "medicine_code": "KEML-PARA",
        "medicine_name": "Paracetamol",
        "excluded_donors": [],
        "destination": {
            "facility_id": "dest",
            "facility_code": "D",
            "facility_name": "Destination",
            "transfer_eligible": True,
            "stock": "100",
            "safety": "20",
            "points": [["2026-10-03", "10"]],
            "incoming": [],
            "transfers": {"incoming": [], "outgoing": []},
        },
        "donors": [],
    }
    params = {
        "demand_adjustment_pct": 0,
        "inventory_adjustment_pct": 0,
        "lead_time_adjustment_days": 0,
        "horizon_days": 1,
    }
    result = simulate(context, params)
    assert Decimal(str(result["baseline"]["current_stock"])) == Decimal("100")
    assert "transfer_in_quantity" in result["baseline"]
    assert result["baseline"]["transfer_in_quantity"] == 0


def test_manual_receipt_rolls_back_balance_batch_and_movements_on_failure(db, monkeypatch):
    facility = _facility(db, "ATOMIC-F", "Atomic Facility")
    medicine = _medicine(db)
    admin = _actor(db, RoleCode.ADMINISTRATOR, facility)

    def fail_audit(*args, **kwargs):
        raise RuntimeError("simulated audit failure")

    monkeypatch.setattr("app.services.inventory.log_audit_event", fail_audit)
    with pytest.raises(RuntimeError):
        _record(
            db,
            admin,
            facility,
            medicine,
            InventoryTransactionType.RECEIPT,
            "5",
            batch_number="ATOMIC-B",
            expiry_date=date.today() + timedelta(days=30),
        )
    db.expire_all()
    assert db.scalars(select(InventoryBalance)).all() == []
    assert db.scalars(select(InventoryTransaction)).all() == []
    assert db.scalars(select(Batch)).all() == []
    assert db.scalars(select(BatchMovement)).all() == []


def test_purchase_order_receipt_with_batch_rolls_back_atomically(db, monkeypatch):
    facility = _facility(db, "ATOMIC-PO-F", "Atomic PO Facility")
    medicine = _medicine(db)
    manager = _actor(db, RoleCode.SUPPLY_CHAIN_MANAGER, facility)
    today = date.today()
    order = create_purchase_order(
        db,
        PurchaseOrderCreate(
            facility_id=facility.id,
            medicine_id=medicine.id,
            supplier_name="Synthetic Supplier",
            quantity=Decimal("10"),
            reference_number="PO-ATOMIC-BATCH",
            expected_delivery_date=today + timedelta(days=1),
        ),
        manager,
    )

    def fail_audit(*args, **kwargs):
        if kwargs.get("action") == "PURCHASE_ORDER_RECEIVED":
            raise RuntimeError("simulated audit failure")
        return None

    monkeypatch.setattr("app.services.ordering.log_audit_event", fail_audit)
    with pytest.raises(RuntimeError):
        receive_purchase_order(
            db,
            order.id,
            PurchaseOrderReceive(
                quantity=Decimal("4"),
                received_date=today,
                client_request_key="atomic-po-batch",
                batch_number="ATOMIC-PO-B",
                expiry_date=today + timedelta(days=30),
            ),
            manager,
        )
    db.expire_all()
    assert db.scalars(select(InventoryBalance)).all() == []
    assert db.scalars(select(InventoryTransaction)).all() == []
    assert db.scalars(select(Batch)).all() == []
    assert db.scalars(select(BatchMovement)).all() == []
    refreshed = db.get(type(order), order.id)
    assert refreshed.status.value == "CONFIRMED"


@pytest.fixture
def api_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    today = date.today()
    with Session(engine) as db:
        facility_a = _facility(db, "API-A", "API Facility A")
        facility_b = _facility(db, "API-B", "API Facility B")
        medicine_a = _medicine(db, "API-M-A")
        medicine_b = _medicine(db, "API-M-B")
        manager = _actor(db, RoleCode.SUPPLY_CHAIN_MANAGER, facility_a)
        admin = _actor(db, RoleCode.ADMINISTRATOR, facility_a)
        officer_a = _actor(db, RoleCode.INVENTORY_OFFICER, facility_a)
        _balance(db, facility_a, medicine_a, Decimal("100"))
        _policy(db, facility_a, medicine_a, safety_stock=Decimal("20"))
        _forecast(db, facility_a, medicine_a, daily=Decimal("10"), today=today)
        db.add_all(
            [
                Batch(
                    facility_id=facility_a.id,
                    medicine_id=medicine_a.id,
                    batch_number="A-EXPIRED",
                    expiry_date=today - timedelta(days=1),
                    quantity=Decimal("10"),
                ),
                Batch(
                    facility_id=facility_a.id,
                    medicine_id=medicine_a.id,
                    batch_number="A-NEAR",
                    expiry_date=today + timedelta(days=30),
                    quantity=Decimal("20"),
                ),
                Batch(
                    facility_id=facility_a.id,
                    medicine_id=medicine_a.id,
                    batch_number="A-FAR",
                    expiry_date=today + timedelta(days=200),
                    quantity=Decimal("5"),
                ),
                Batch(
                    facility_id=facility_b.id,
                    medicine_id=medicine_a.id,
                    batch_number="B-NEAR",
                    expiry_date=today + timedelta(days=30),
                    quantity=Decimal("7"),
                ),
                Batch(
                    facility_id=facility_a.id,
                    medicine_id=medicine_b.id,
                    batch_number="A-MED-B",
                    expiry_date=today + timedelta(days=20),
                    quantity=Decimal("3"),
                ),
            ]
        )
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield {
                "client": client,
                "db": db,
                "today": today,
                "facility_a": facility_a,
                "facility_b": facility_b,
                "medicine_a": medicine_a,
                "medicine_b": medicine_b,
                "manager": manager,
                "admin": admin,
                "officer_a": officer_a,
            }
        app.dependency_overrides.clear()
    engine.dispose()


def _headers(user: User) -> dict[str, str]:
    return {
        "Authorization": "Bearer "
        + create_access_token(str(user.id), user.role.code.value)
    }


def test_batches_api_filters_and_officer_scoping(api_env):
    client = api_env["client"]
    assert client.get("/api/v1/batches").status_code == 401

    default = client.get("/api/v1/batches", headers=_headers(api_env["manager"]))
    assert default.status_code == 200
    default_rows = default.json()["data"]
    assert {row["batch_number"] for row in default_rows} == {
        "A-NEAR",
        "B-NEAR",
        "A-MED-B",
    }

    expired = client.get(
        "/api/v1/batches",
        params={"expired": "true"},
        headers=_headers(api_env["manager"]),
    )
    assert expired.status_code == 200
    expired_rows = expired.json()["data"]
    assert [row["batch_number"] for row in expired_rows] == ["A-EXPIRED"]
    assert expired_rows[0]["expired"] is True

    within = client.get(
        "/api/v1/batches",
        params={"within_days": 20, "expired": "false"},
        headers=_headers(api_env["manager"]),
    )
    assert within.status_code == 200
    assert [row["batch_number"] for row in within.json()["data"]] == ["A-MED-B"]

    by_medicine = client.get(
        "/api/v1/batches",
        params={"medicine_id": str(api_env["medicine_b"].id)},
        headers=_headers(api_env["manager"]),
    )
    assert by_medicine.status_code == 200
    assert [row["batch_number"] for row in by_medicine.json()["data"]] == ["A-MED-B"]

    far = client.get(
        "/api/v1/batches",
        params={
            "facility_id": str(api_env["facility_a"].id),
            "expired": "false",
            "expiring_within_days": 365,
        },
        headers=_headers(api_env["manager"]),
    )
    assert far.status_code == 200
    assert {row["batch_number"] for row in far.json()["data"]} == {
        "A-NEAR",
        "A-FAR",
        "A-MED-B",
    }

    officer = _headers(api_env["officer_a"])
    officer_default = client.get("/api/v1/batches", headers=officer)
    assert officer_default.status_code == 200
    assert {row["batch_number"] for row in officer_default.json()["data"]} == {
        "A-NEAR",
        "A-MED-B",
    }
    forbidden = client.get(
        "/api/v1/batches",
        params={"facility_id": str(api_env["facility_b"].id)},
        headers=officer,
    )
    assert forbidden.status_code == 403
    own = client.get(
        "/api/v1/batches",
        params={"facility_id": str(api_env["facility_a"].id)},
        headers=officer,
    )
    assert own.status_code == 200
    assert all(
        row["facility_id"] == str(api_env["facility_a"].id)
        for row in own.json()["data"]
    )


def test_risk_api_returns_expired_quantity(api_env):
    response = api_env["client"].post(
        "/api/v1/risk-assessments/generate",
        json={
            "facility_id": str(api_env["facility_a"].id),
            "medicine_id": str(api_env["medicine_a"].id),
        },
        headers=_headers(api_env["admin"]),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert Decimal(str(body["expired_quantity"])) == Decimal("10")
    assert Decimal(str(body["inventory_on_hand"])) == Decimal("100")
    listed = api_env["client"].get(
        "/api/v1/risk-assessments",
        headers=_headers(api_env["manager"]),
    )
    assert listed.status_code == 200
    assert Decimal(str(listed.json()["data"][0]["expired_quantity"])) == Decimal("10")


def test_migration_trims_over_allocated_batches_and_downgrade_removes_new_objects(tmp_path):
    url = f"sqlite:///{tmp_path / 'batches_migration.sqlite'}"
    env = {**os.environ, "DATABASE_URL": url, "DEBUG": "false"}
    repo = Path(__file__).resolve().parents[1]

    def alembic(*args: str) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr

    alembic("upgrade", "20270101_order_receiving")
    engine = create_engine(url)
    today = date.today()
    with Session(engine) as db:
        facility = Facility(code="MIG-F", name="Migration Facility", is_active=True)
        medicine = Medicine(code="MIG-M", generic_name="Paracetamol", is_active=True)
        db.add_all([facility, medicine])
        db.flush()
        db.add(
            InventoryBalance(
                facility_id=facility.id,
                medicine_id=medicine.id,
                quantity_on_hand=Decimal("50"),
            )
        )
        db.add_all(
            [
                Batch(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    batch_number="EARLIEST",
                    expiry_date=today + timedelta(days=10),
                    quantity=Decimal("30"),
                ),
                Batch(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    batch_number="MIDDLE",
                    expiry_date=today + timedelta(days=20),
                    quantity=Decimal("20"),
                ),
                Batch(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    batch_number="LATEST",
                    expiry_date=today + timedelta(days=30),
                    quantity=Decimal("25"),
                ),
            ]
        )
        db.commit()

    alembic("upgrade", "head")
    inspector = inspect(engine)
    assert "batch_movements" in inspector.get_table_names()
    assert "expired_quantity" in {
        column["name"] for column in inspector.get_columns("risk_assessments")
    }
    with Session(engine) as db:
        quantities = {
            row.batch_number: Decimal(row.quantity)
            for row in db.scalars(select(Batch)).all()
        }
    assert quantities == {
        "EARLIEST": Decimal("5"),
        "MIDDLE": Decimal("20"),
        "LATEST": Decimal("25"),
    }

    alembic("downgrade", "20270101_order_receiving")
    inspector = inspect(engine)
    assert "batch_movements" not in inspector.get_table_names()
    assert "expired_quantity" not in {
        column["name"] for column in inspector.get_columns("risk_assessments")
    }
    with Session(engine) as db:
        kept = {
            row.batch_number: Decimal(row.quantity)
            for row in db.scalars(select(Batch)).all()
        }
    assert kept == quantities
    engine.dispose()
