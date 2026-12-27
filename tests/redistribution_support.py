from datetime import date, timedelta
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
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    Role,
    RoleCode,
    User,
)

HORIZON = 14


def _add_forecast(
    db: Session,
    model: MLModelVersion,
    facility: Facility,
    medicine: Medicine,
    daily_demand: Decimal = Decimal("1.00"),
) -> None:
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
            predicted_demand=Decimal(daily_demand),
        )
        for offset in range(HORIZON)
    )


def _add_incoming_order(
    db: Session,
    actor: User,
    facility: Facility,
    medicine: Medicine,
    delivery_day: int,
    quantity: Decimal,
) -> None:
    order = PurchaseOrder(
        facility_id=facility.id,
        supplier_name="Synthetic supplier",
        expected_delivery_date=date.today() + timedelta(days=delivery_day - 1),
        status=PurchaseOrderStatus.CONFIRMED,
        reference_number=f"SYNTH-{uuid4().hex}",
        created_by=actor.id,
    )
    db.add(order)
    db.flush()
    db.add(
        PurchaseOrderItem(
            purchase_order_id=order.id,
            medicine_id=medicine.id,
            quantity_ordered=Decimal(quantity),
            quantity_received=Decimal("0"),
        )
    )


def _populate_env(
    db: Session,
    *,
    donor_stock: Decimal = Decimal("54.00"),
    donor_safety: Decimal = Decimal("10.00"),
    donor_demand: Decimal = Decimal("1.00"),
    donor_incoming: tuple[tuple[int, Decimal], ...] = (),
    destination_stock: Decimal = Decimal("0.00"),
    destination_safety: Decimal = Decimal("10.00"),
    destination_demand: Decimal = Decimal("1.00"),
    destination_incoming: tuple[tuple[int, Decimal], ...] = (),
) -> SimpleNamespace:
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

    facility_config = {
        donor.id: (donor_stock, donor_safety, donor_demand),
        destination.id: (destination_stock, destination_safety, destination_demand),
    }
    for facility in [donor, destination, second_destination, upstream]:
        stock, safety, demand = facility_config.get(
            facility.id, (Decimal("0.00"), Decimal("10.00"), Decimal("1.00"))
        )
        db.add(
            FacilityMedicinePolicy(
                facility_id=facility.id,
                medicine_id=medicine.id,
                safety_stock=Decimal(safety),
                reorder_point=Decimal("0.00"),
                lead_time_days=0,
            )
        )
        db.add(
            InventoryBalance(
                facility_id=facility.id,
                medicine_id=medicine.id,
                quantity_on_hand=Decimal(stock),
            )
        )
        _add_forecast(db, model, facility, medicine, Decimal(demand))

    for facility, incoming in ((donor, donor_incoming), (destination, destination_incoming)):
        for delivery_day, quantity in incoming:
            _add_incoming_order(db, actor, facility, medicine, delivery_day, Decimal(quantity))

    db.commit()
    return SimpleNamespace(
        db=db,
        actor=actor,
        donor=donor,
        destination=destination,
        second_destination=second_destination,
        upstream=upstream,
        medicine=medicine,
    )


@pytest.fixture(name="env")
def env():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield _populate_env(db)


@pytest.fixture(name="env_factory")
def env_factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        def build(**kwargs):
            return _populate_env(db, **kwargs)

        yield build
