from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    AnalyticalExperiment,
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
    RedistributionTransfer,
    RedistributionTransferStatus,
)
from app.services.analytics import operational_summary
from app.services.experiments import (
    ScenarioParameters,
    create_scenario,
    save_experiment,
    simulate,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def add_facility(db, code, stock, safety, demand, model, medicine, today):
    facility = Facility(code=code, name=code, is_active=True, transfer_eligible=True)
    db.add(facility)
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
    run = ForecastRun(
        facility_id=facility.id,
        medicine_id=medicine.id,
        model_version_id=model.id,
        forecast_start_date=today + timedelta(days=1),
        horizon_days=14,
        training_start_date=today - timedelta(days=30),
        training_end_date=today,
        data_points_used=30,
        status=ForecastRunStatus.COMPLETED,
    )
    db.add(run)
    db.flush()
    for offset in range(14):
        db.add(
            ForecastPoint(
                forecast_run_id=run.id,
                target_date=today + timedelta(days=1 + offset),
                predicted_demand=Decimal(demand),
            )
        )
    return facility


def prepare_scenarios(db, *, destination_stock="100", source_stock="500"):
    today = date.today()
    medicine = Medicine(code="SC-M", generic_name="Paracetamol", unit_of_measure="unit")
    model = MLModelVersion(
        code=ForecastModelCode.MOVING_AVERAGE_7D,
        name="Moving Average 7D",
        algorithm="Moving Average",
        version="1.0",
        is_active=True,
    )
    db.add_all([medicine, model])
    db.flush()
    destination = add_facility(
        db, "SC-D", destination_stock, "20", "5", model, medicine, today
    )
    source = add_facility(db, "SC-S", source_stock, "20", "5", model, medicine, today)
    db.commit()
    return SimpleNamespace(
        db=db,
        today=today,
        medicine=medicine,
        destination=destination,
        source=source,
    )


def add_transfer(db, *, source, destination, medicine, quantity, status, dispatched_at=None):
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
        dispatched_at=dispatched_at,
    )
    db.add(transfer)
    db.commit()
    return transfer


def legacy_context():
    today = date(2026, 10, 2)

    def position(name, stock):
        return {
            "facility_id": name,
            "facility_name": name,
            "transfer_eligible": True,
            "stock": str(stock),
            "safety": "20",
            "forecast_run_id": "run",
            "points": [
                [str(today + timedelta(days=i + 1)), "5"] for i in range(14)
            ],
            "incoming": [],
        }

    return {
        "version": "scenario-1.1",
        "assessment_date": str(today),
        "destination": position("destination", 100),
        "donors": [position("donor", 150)],
    }


def test_old_scenario_1_1_replays_without_transfer_fields(db):
    ctx = legacy_context()
    params = ScenarioParameters(
        facility_id=uuid4(), medicine_id=uuid4()
    ).model_dump(mode="json")
    result = simulate(ctx, params)
    legacy_outcome_keys = {
        "daily_demand",
        "current_stock",
        "days_to_breach",
        "risk_level",
        "projected_shortage",
        "end_shortage",
        "projected_end_inventory",
        "incoming_quantity",
        "projected_stockout_date",
        "available_surplus",
        "trajectory",
        "feasible_donor",
        "feasible_donor_id",
        "recommended_quantity",
        "redistribution_feasible",
    }
    assert set(result["baseline"]) == legacy_outcome_keys
    assert set(result["scenario"]) == legacy_outcome_keys
    assert set(result["differences"]) == {
        "daily_demand",
        "current_stock",
        "projected_shortage",
        "recommended_quantity",
        "incoming_quantity",
        "days_to_breach",
        "risk_level",
        "feasible_donor",
    }
    record = save_experiment(db, "SCENARIO", params, ctx, result)
    saved = db.get(AnalyticalExperiment, record.id)
    assert simulate(saved.context, saved.parameters) == saved.result


def test_new_scenario_stores_transfers_and_delays_only_purchase_orders(db):
    env = prepare_scenarios(db)
    order = PurchaseOrder(
        facility_id=env.destination.id,
        supplier_name="Synthetic supplier",
        expected_delivery_date=env.today + timedelta(days=10),
        status=PurchaseOrderStatus.CONFIRMED,
        reference_number="OT-PO-1",
        created_by=uuid4(),
    )
    db.add(order)
    db.flush()
    db.add(
        PurchaseOrderItem(
            purchase_order_id=order.id,
            medicine_id=env.medicine.id,
            quantity_ordered=Decimal("50"),
            quantity_received=Decimal("0"),
        )
    )
    add_transfer(
        db,
        source=env.source,
        destination=env.destination,
        medicine=env.medicine,
        quantity="40",
        status=RedistributionTransferStatus.APPROVED,
    )

    result = create_scenario(
        db,
        ScenarioParameters(
            facility_id=env.destination.id,
            medicine_id=env.medicine.id,
            lead_time_adjustment_days=7,
        ),
    )
    record = db.get(AnalyticalExperiment, result["id"])
    assert record.context["version"] == "scenario-1.3"
    destination_snapshot = record.context["destination"]
    assert len(destination_snapshot["transfers"]["incoming"]) == 1
    assert destination_snapshot["transfers"]["incoming"][0][0] == (
        env.today + timedelta(days=2)
    ).isoformat()
    assert Decimal(destination_snapshot["transfers"]["incoming"][0][1]) == Decimal("40")
    assert destination_snapshot["transfers"]["outgoing"] == []
    source_snapshot = next(
        donor
        for donor in record.context["donors"]
        if donor["facility_id"] == str(env.source.id)
    )
    assert source_snapshot["transfers"]["incoming"] == []
    assert len(source_snapshot["transfers"]["outgoing"]) == 1
    assert source_snapshot["transfers"]["outgoing"][0][0] == (
        env.today + timedelta(days=1)
    ).isoformat()
    assert Decimal(source_snapshot["transfers"]["outgoing"][0][1]) == Decimal("40")

    assert result["baseline"]["incoming_quantity"] == 50
    assert result["baseline"]["transfer_in_quantity"] == 40
    assert result["baseline"]["transfer_out_quantity"] == 0
    assert result["baseline"]["projected_end_inventory"] == 120
    assert result["scenario"]["incoming_quantity"] == 0
    assert result["scenario"]["transfer_in_quantity"] == 40
    assert result["scenario"]["transfer_out_quantity"] == 0
    assert result["scenario"]["projected_end_inventory"] == 70
    assert simulate(record.context, record.parameters) == record.result


def test_analytics_uses_open_transfers_in_position_snapshots(db):
    env = prepare_scenarios(db, destination_stock="30", source_stock="200")
    before = operational_summary(db)
    assert before["inventory"]["projected_shortage_items"] == 1
    assert before["inventory"]["surplus_items"] == 1

    add_transfer(
        db,
        source=env.source,
        destination=env.destination,
        medicine=env.medicine,
        quantity="100",
        status=RedistributionTransferStatus.APPROVED,
    )
    after = operational_summary(db)
    assert after["inventory"]["projected_shortage_items"] == 0
    assert after["inventory"]["surplus_items"] == 2
