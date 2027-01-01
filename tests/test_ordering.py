from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from secrets import token_urlsafe
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import (
    AuditLog,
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
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderReceipt,
    PurchaseOrderStatus,
    RedistributionRecommendation,
    RedistributionRecommendationStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RiskAssessment,
    Role,
    RoleCode,
    User,
)
from app.schemas.ordering import PurchaseOrderCreate, PurchaseOrderReceive
from app.services.ordering import (
    REVIEW_PERIOD_DAYS,
    cancel_purchase_order,
    change_expected_delivery_date,
    close_short_purchase_order,
    create_purchase_order,
    get_supplier_performance,
    receive_purchase_order,
    suggest_order_quantity,
)
from app.services.risk import generate_risk_assessment


def auth_headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def add_forecast(
    db: Session,
    model: MLModelVersion,
    facility_id,
    medicine_id,
    *,
    days: int = 10,
    daily: Decimal = Decimal("3"),
    start: date | None = None,
    generated_at: datetime | None = None,
) -> ForecastRun:
    start = start or date.today()
    run = ForecastRun(
        facility_id=facility_id,
        medicine_id=medicine_id,
        model_version_id=model.id,
        generated_at=generated_at or datetime.now(timezone.utc),
        forecast_start_date=start,
        horizon_days=days,
        training_start_date=start - timedelta(days=30),
        training_end_date=start - timedelta(days=1),
        data_points_used=30,
        status=ForecastRunStatus.COMPLETED,
    )
    db.add(run)
    db.flush()
    for offset in range(days):
        db.add(
            ForecastPoint(
                forecast_run_id=run.id,
                target_date=start + timedelta(days=offset),
                predicted_demand=daily,
            )
        )
    db.commit()
    return run


def add_transfer(
    db: Session,
    *,
    source_facility_id,
    destination_facility_id,
    medicine_id,
    quantity: Decimal,
    status: RedistributionTransferStatus,
    actor_id,
):
    now = datetime.now(timezone.utc)
    recommendation = RedistributionRecommendation(
        source_facility_id=source_facility_id,
        destination_facility_id=destination_facility_id,
        medicine_id=medicine_id,
        status=RedistributionRecommendationStatus.APPROVED,
        planning_horizon_days=14,
        source_surplus_units=Decimal("100"),
        destination_shortage_units=Decimal("100"),
        recommended_quantity=quantity,
        source_inventory_before=Decimal("100"),
        destination_inventory_before=Decimal("0"),
        source_safety_stock=Decimal("0"),
        destination_safety_stock=Decimal("0"),
        source_projected_end_inventory=Decimal("100"),
        destination_projected_end_inventory=Decimal("0"),
        constraint_results={},
        expires_at=now + timedelta(days=1),
        created_by=actor_id,
    )
    db.add(recommendation)
    db.flush()
    transfer = RedistributionTransfer(
        recommendation_id=recommendation.id,
        source_facility_id=source_facility_id,
        destination_facility_id=destination_facility_id,
        medicine_id=medicine_id,
        quantity=quantity,
        status=status,
        approved_by=actor_id,
        approved_at=now,
        dispatched_by=actor_id if status == RedistributionTransferStatus.IN_TRANSIT else None,
        dispatched_at=now if status == RedistributionTransferStatus.IN_TRANSIT else None,
    )
    db.add(transfer)
    db.commit()
    return transfer


def add_order_row(
    db: Session,
    *,
    facility_id,
    medicine_id,
    actor_id,
    reference: str,
    ordered: Decimal = Decimal("10"),
    received: Decimal = Decimal("0"),
    status: PurchaseOrderStatus = PurchaseOrderStatus.CONFIRMED,
    expected: date | None = None,
    order_date: date | None = None,
):
    order = PurchaseOrder(
        facility_id=facility_id,
        supplier_name="Synthetic Supplier",
        expected_delivery_date=expected or date.today() + timedelta(days=2),
        status=status,
        reference_number=reference,
        created_by=actor_id,
        order_date=order_date or date.today(),
        closed_at=(
            datetime.now(timezone.utc)
            if status in (PurchaseOrderStatus.RECEIVED, PurchaseOrderStatus.CANCELLED)
            else None
        ),
    )
    db.add(order)
    db.flush()
    db.add(
        PurchaseOrderItem(
            purchase_order_id=order.id,
            medicine_id=medicine_id,
            quantity_ordered=ordered,
            quantity_received=received,
        )
    )
    db.commit()
    return order


@pytest.fixture
def env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False, class_=Session
    )
    with Session(engine) as db:
        roles = {
            code: Role(code=code, name=code.value)
            for code in (
                RoleCode.ADMINISTRATOR,
                RoleCode.SUPPLY_CHAIN_MANAGER,
                RoleCode.INVENTORY_OFFICER,
            )
        }
        db.add_all(roles.values())
        db.flush()
        facility_a = Facility(code="ORD-A", name="Ordering Facility A", is_active=True)
        facility_b = Facility(code="ORD-B", name="Ordering Facility B", is_active=True)
        medicine_1 = Medicine(code="ORD-M1", generic_name="Medicine One", is_active=True)
        medicine_2 = Medicine(code="ORD-M2", generic_name="Medicine Two", is_active=True)
        model = MLModelVersion(
            code=ForecastModelCode.MOVING_AVERAGE_7D,
            name="Moving Average 7D",
            algorithm="Moving Average",
            version="1.0",
            is_active=True,
        )
        db.add_all([facility_a, facility_b, medicine_1, medicine_2, model])
        db.flush()
        admin = User(
            email="admin@ordering.test",
            full_name="Ordering Admin",
            password_hash=hash_password(token_urlsafe(18)),
            role=roles[RoleCode.ADMINISTRATOR],
            is_active=True,
        )
        manager = User(
            email="manager@ordering.test",
            full_name="Ordering Manager",
            password_hash=hash_password(token_urlsafe(18)),
            role=roles[RoleCode.SUPPLY_CHAIN_MANAGER],
            is_active=True,
        )
        officer_a = User(
            email="officer-a@ordering.test",
            full_name="Ordering Officer A",
            password_hash=hash_password(token_urlsafe(18)),
            role=roles[RoleCode.INVENTORY_OFFICER],
            facility_id=facility_a.id,
            is_active=True,
        )
        officer_b = User(
            email="officer-b@ordering.test",
            full_name="Ordering Officer B",
            password_hash=hash_password(token_urlsafe(18)),
            role=roles[RoleCode.INVENTORY_OFFICER],
            facility_id=facility_b.id,
            is_active=True,
        )
        db.add_all([admin, manager, officer_a, officer_b])
        db.add_all(
            [
                FacilityMedicinePolicy(
                    facility_id=facility_a.id,
                    medicine_id=medicine_1.id,
                    safety_stock=Decimal("20"),
                    reorder_point=Decimal("40"),
                    lead_time_days=5,
                ),
                FacilityMedicinePolicy(
                    facility_id=facility_b.id,
                    medicine_id=medicine_1.id,
                    safety_stock=Decimal("10"),
                    reorder_point=Decimal("20"),
                    lead_time_days=5,
                ),
                FacilityMedicinePolicy(
                    facility_id=facility_a.id,
                    medicine_id=medicine_2.id,
                    safety_stock=Decimal("0"),
                    reorder_point=Decimal("0"),
                    lead_time_days=0,
                ),
                InventoryBalance(
                    facility_id=facility_a.id,
                    medicine_id=medicine_1.id,
                    quantity_on_hand=Decimal("30"),
                ),
                InventoryBalance(
                    facility_id=facility_a.id,
                    medicine_id=medicine_2.id,
                    quantity_on_hand=Decimal("0"),
                ),
                InventoryBalance(
                    facility_id=facility_b.id,
                    medicine_id=medicine_1.id,
                    quantity_on_hand=Decimal("0"),
                ),
            ]
        )
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(
                engine=engine,
                db=db,
                client=client,
                session_factory=session_factory,
                admin=admin,
                manager=manager,
                officer_a=officer_a,
                officer_b=officer_b,
                facility_a=facility_a,
                facility_b=facility_b,
                medicine_1=medicine_1,
                medicine_2=medicine_2,
                model=model,
            )
        app.dependency_overrides.clear()
    engine.dispose()


def create_order(env, user=None, **overrides):
    user = user or env.manager
    payload = {
        "facility_id": str(env.facility_a.id),
        "medicine_id": str(env.medicine_1.id),
        "supplier_name": "Synthetic Supplier",
        "quantity": 10,
        "reference_number": "PO-TEST-001",
        "expected_delivery_date": str(date.today() + timedelta(days=2)),
    }
    payload.update(overrides)
    return env.client.post(
        "/api/v1/purchase-orders", json=payload, headers=auth_headers(user)
    )


def test_suggestion_hand_calculated_with_short_forecast_open_orders_and_transfers(env):
    assert REVIEW_PERIOD_DAYS == 14
    add_forecast(env.db, env.model, env.facility_a.id, env.medicine_1.id, days=10, daily=Decimal("3"))
    # Open order remaining = 20 - 8 = 12; closed order is ignored.
    add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="OPEN-1",
        ordered=Decimal("20"),
        received=Decimal("8"),
        status=PurchaseOrderStatus.PARTIALLY_RECEIVED,
    )
    add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="CLOSED-1",
        ordered=Decimal("50"),
        received=Decimal("50"),
        status=PurchaseOrderStatus.RECEIVED,
    )
    # Incoming approved transfer 7; outgoing reserved approved transfer 4.
    add_transfer(
        env.db,
        source_facility_id=env.facility_b.id,
        destination_facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        quantity=Decimal("7"),
        status=RedistributionTransferStatus.APPROVED,
        actor_id=env.admin.id,
    )
    add_transfer(
        env.db,
        source_facility_id=env.facility_a.id,
        destination_facility_id=env.facility_b.id,
        medicine_id=env.medicine_1.id,
        quantity=Decimal("4"),
        status=RedistributionTransferStatus.APPROVED,
        actor_id=env.admin.id,
    )

    response = env.client.get(
        "/api/v1/purchase-orders/suggestion",
        params={
            "facility_id": str(env.facility_a.id),
            "medicine_id": str(env.medicine_1.id),
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 200
    body = response.json()
    # P = 5 + 14 = 19; short forecast average 3 x 19 = 57.
    # 57 + 20 safety - 30 on hand - 12 open - 7 incoming + 4 reserved = 32.
    assert body["review_period_days"] == 14
    assert body["lead_time_days"] == 5
    assert body["planning_horizon_days"] == 19
    assert body["forecast_days_available"] == 10
    assert body["used_average_daily_demand"] is True
    assert Decimal(body["average_daily_demand"]) == Decimal("3")
    assert Decimal(body["forecast_demand"]) == Decimal("57")
    assert Decimal(body["demand_over_planning_period"]) == Decimal("57")
    assert Decimal(body["safety_stock"]) == Decimal("20")
    assert Decimal(body["inventory_on_hand"]) == Decimal("30")
    assert Decimal(body["on_hand"]) == Decimal("30")
    assert Decimal(body["open_order_remaining"]) == Decimal("12")
    assert Decimal(body["incoming_transfers"]) == Decimal("7")
    assert Decimal(body["reserved_transfers"]) == Decimal("4")
    assert Decimal(body["suggested_quantity"]) == Decimal("32")


def test_suggestion_rounds_up_to_whole_units_and_never_goes_below_zero(env):
    add_forecast(
        env.db,
        env.model,
        env.facility_a.id,
        env.medicine_2.id,
        days=3,
        daily=Decimal("0.75"),
    )
    # P = 0 + 14 = 14; short forecast avg 0.75 x 14 = 10.5; safety 0; on hand 0.
    response = env.client.get(
        "/api/v1/purchase-orders/suggestion",
        params={
            "facility_id": str(env.facility_a.id),
            "medicine_id": str(env.medicine_2.id),
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 200
    assert Decimal(response.json()["suggested_quantity"]) == Decimal("11")

    balance = env.db.scalar(
        select(InventoryBalance).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_2.id,
        )
    )
    balance.quantity_on_hand = Decimal("500")
    env.db.commit()
    response = env.client.get(
        "/api/v1/purchase-orders/suggestion",
        params={
            "facility_id": str(env.facility_a.id),
            "medicine_id": str(env.medicine_2.id),
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 200
    assert Decimal(response.json()["suggested_quantity"]) == Decimal("0")


def test_suggestion_requires_a_fresh_completed_forecast(env):
    response = env.client.get(
        "/api/v1/purchase-orders/suggestion",
        params={
            "facility_id": str(env.facility_a.id),
            "medicine_id": str(env.medicine_1.id),
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 422
    assert "forecast" in response.json()["detail"].lower()

    add_forecast(
        env.db,
        env.model,
        env.facility_a.id,
        env.medicine_1.id,
        days=5,
        start=date.today() - timedelta(days=5),
    )
    response = env.client.get(
        "/api/v1/purchase-orders/suggestion",
        params={
            "facility_id": str(env.facility_a.id),
            "medicine_id": str(env.medicine_1.id),
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 422
    assert "forecast" in response.json()["detail"].lower()
    assert "stale" in response.json()["detail"].lower()


def test_create_order_defaults_expected_date_and_audits(env):
    response = env.client.post(
        "/api/v1/purchase-orders",
        json={
            "facility_id": str(env.facility_a.id),
            "medicine_id": str(env.medicine_1.id),
            "supplier": "KEMSA Synthetic",
            "quantity": 12,
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "CONFIRMED"
    assert body["supplier_name"] == "KEMSA Synthetic"
    assert body["order_date"] == date.today().isoformat()
    assert body["closed_at"] is None
    assert body["expected_delivery_date"] == (
        date.today() + timedelta(days=5)
    ).isoformat()
    assert body["reference_number"].startswith("PO-")
    assert body["overdue"] is False
    assert len(body["items"]) == 1
    assert Decimal(body["items"][0]["quantity_ordered"]) == Decimal("12")
    assert Decimal(body["items"][0]["quantity_received"]) == Decimal("0")
    assert body["receipts"] == []
    order = env.db.get(PurchaseOrder, UUID(body["id"]))
    assert order is not None
    audits = env.db.scalars(
        select(AuditLog).where(
            AuditLog.entity_id == order.id,
            AuditLog.action == "PURCHASE_ORDER_CREATED",
        )
    ).all()
    assert len(audits) == 1


@pytest.mark.parametrize(
    "overrides,expected_status",
    [
        ({"quantity": 0}, 422),
        ({"quantity": -3}, 422),
        ({"supplier_name": ""}, 422),
        ({"supplier_name": None}, 422),
        ({"expected_delivery_date": str(date.today() - timedelta(days=1))}, 422),
    ],
)
def test_create_order_validates_inputs(env, overrides, expected_status):
    payload = {
        "facility_id": str(env.facility_a.id),
        "medicine_id": str(env.medicine_1.id),
        "supplier_name": "Synthetic Supplier",
        "quantity": 5,
        "reference_number": "PO-INVALID-1",
        "expected_delivery_date": str(date.today() + timedelta(days=1)),
    }
    payload.update(overrides)
    response = env.client.post(
        "/api/v1/purchase-orders", json=payload, headers=auth_headers(env.manager)
    )
    assert response.status_code == expected_status


def test_create_order_rejects_duplicate_reference(env):
    first = create_order(env, reference_number="PO-DUP-1")
    assert first.status_code == 201
    second = create_order(env, reference_number="PO-DUP-1")
    assert second.status_code == 409
    assert env.db.scalar(
        select(func.count()).select_from(PurchaseOrder).where(
            PurchaseOrder.reference_number == "PO-DUP-1"
        )
    ) == 1


def test_change_expected_date_only_on_open_orders_and_audits(env):
    order = create_order(env).json()
    new_date = date.today() + timedelta(days=9)
    response = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/expected-date",
        json={"expected_delivery_date": str(new_date)},
        headers=auth_headers(env.admin),
    )
    assert response.status_code == 200
    assert response.json()["expected_delivery_date"] == new_date.isoformat()
    audits = env.db.scalars(
        select(AuditLog).where(AuditLog.action == "PURCHASE_ORDER_EXPECTED_DATE_CHANGED")
    ).all()
    assert len(audits) == 1

    past = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/expected-date",
        json={"expected_date": str(date.today() - timedelta(days=1))},
        headers=auth_headers(env.manager),
    )
    assert past.status_code == 422

    # Partially received orders are still open and can be rescheduled.
    partial = create_order(env, reference_number="PO-PARTIAL-RESCHEDULE").json()
    received = env.client.post(
        f"/api/v1/purchase-orders/{partial['id']}/receive",
        json={"quantity": 2, "received_date": str(date.today()), "client_request_key": "resched-1"},
        headers=auth_headers(env.manager),
    )
    assert received.status_code == 200
    assert received.json()["status"] == "PARTIALLY_RECEIVED"
    rescheduled = env.client.post(
        f"/api/v1/purchase-orders/{partial['id']}/expected-date",
        json={"expected_delivery_date": str(new_date)},
        headers=auth_headers(env.manager),
    )
    assert rescheduled.status_code == 200

    cancelled = create_order(env, reference_number="PO-CANCELLED-RESCHEDULE").json()
    assert env.client.post(
        f"/api/v1/purchase-orders/{cancelled['id']}/cancel",
        json={},
        headers=auth_headers(env.manager),
    ).status_code == 200
    rejected = env.client.post(
        f"/api/v1/purchase-orders/{cancelled['id']}/expected-date",
        json={"expected_delivery_date": str(new_date)},
        headers=auth_headers(env.manager),
    )
    assert rejected.status_code == 409


def test_receive_partial_then_full_writes_ledger_receipts_and_audits(env):
    order = create_order(env, quantity=10).json()
    order_id = order["id"]
    initial_balance = env.db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_1.id,
        )
    )
    partial = env.client.post(
        f"/api/v1/purchase-orders/{order_id}/receive",
        json={
            "quantity": 4,
            "received_date": str(date.today()),
            "client_request_key": "receive-1",
        },
        headers=auth_headers(env.manager),
    )
    assert partial.status_code == 200
    body = partial.json()
    assert body["status"] == "PARTIALLY_RECEIVED"
    assert Decimal(body["items"][0]["quantity_received"]) == Decimal("4")
    assert Decimal(body["items"][0]["remaining_quantity"]) == Decimal("6")
    assert len(body["receipts"]) == 1
    receipt = body["receipts"][0]
    assert receipt["client_request_key"] == "receive-1"
    assert Decimal(receipt["quantity"]) == Decimal("4")
    assert receipt["received_by"] == str(env.manager.id)
    tx = env.db.get(InventoryTransaction, UUID(receipt["inventory_transaction_id"]))
    assert tx is not None
    assert tx.transaction_type == InventoryTransactionType.RECEIPT
    assert tx.transaction_date == date.today()
    assert Decimal(tx.quantity) == Decimal("4")
    env.db.expire_all()
    assert env.db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_1.id,
        )
    ) == initial_balance + Decimal("4")

    full = env.client.post(
        f"/api/v1/purchase-orders/{order_id}/receive",
        json={
            "quantity": 6,
            "received_date": str(date.today()),
            "client_request_key": "receive-2",
        },
        headers=auth_headers(env.officer_a),
    )
    assert full.status_code == 200
    body = full.json()
    assert body["status"] == "RECEIVED"
    assert body["closed_at"] is not None
    assert Decimal(body["items"][0]["quantity_received"]) == Decimal("10")
    assert len(body["receipts"]) == 2
    assert env.db.scalar(
        select(func.count()).select_from(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
        )
    ) == 2
    assert env.db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "PURCHASE_ORDER_RECEIVED"
        )
    ) == 2


@pytest.mark.parametrize(
    "payload,expected_status",
    [
        ({"quantity": 0, "client_request_key": "bad-1"}, 422),
        ({"quantity": -1, "client_request_key": "bad-2"}, 422),
        ({"quantity": 11, "client_request_key": "bad-3"}, 409),
        (
            {
                "quantity": 1,
                "received_date": str(date.today() + timedelta(days=1)),
                "client_request_key": "bad-4",
            },
            422,
        ),
    ],
)
def test_receive_validates_quantity_and_dates(env, payload, expected_status):
    order = create_order(env, quantity=10).json()
    payload = {"received_date": str(date.today()), **payload}
    response = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/receive",
        json=payload,
        headers=auth_headers(env.manager),
    )
    assert response.status_code == expected_status
    assert env.db.scalar(
        select(func.count()).select_from(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
        )
    ) == 0
    assert env.db.scalar(select(func.count()).select_from(PurchaseOrderReceipt)) == 0


def test_receive_rejects_date_before_order_date(env):
    order = add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PO-OLD-DATE",
        order_date=date.today() - timedelta(days=4),
    )
    response = env.client.post(
        f"/api/v1/purchase-orders/{order.id}/receive",
        json={
            "quantity": 1,
            "received_date": str(date.today() - timedelta(days=5)),
            "client_request_key": "before-order-date",
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 422
    assert env.db.scalar(select(func.count()).select_from(PurchaseOrderReceipt)) == 0


def test_cancel_only_when_nothing_received(env):
    order = create_order(env, reference_number="PO-CANCEL-1").json()
    cancelled = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/cancel",
        json={"reason": "Synthetic cancellation"},
        headers=auth_headers(env.manager),
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert cancelled.json()["closed_at"] is not None
    assert env.db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "PURCHASE_ORDER_CANCELLED"
        )
    ) == 1
    again = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/cancel",
        json={},
        headers=auth_headers(env.manager),
    )
    assert again.status_code == 409

    partial = create_order(env, reference_number="PO-CANCEL-2").json()
    assert env.client.post(
        f"/api/v1/purchase-orders/{partial['id']}/receive",
        json={"quantity": 2, "received_date": str(date.today()), "client_request_key": "cancel-recv"},
        headers=auth_headers(env.manager),
    ).status_code == 200
    rejected = env.client.post(
        f"/api/v1/purchase-orders/{partial['id']}/cancel",
        json={},
        headers=auth_headers(env.manager),
    )
    assert rejected.status_code == 409
    assert env.db.get(PurchaseOrder, UUID(partial["id"])).status == PurchaseOrderStatus.PARTIALLY_RECEIVED
    assert env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/receive",
        json={"quantity": 1, "received_date": str(date.today()), "client_request_key": "after-cancel"},
        headers=auth_headers(env.manager),
    ).status_code == 409


def test_close_short_requires_partial_receipt_and_preserves_ordered_quantity(env):
    order = create_order(env, quantity=10, reference_number="PO-CLOSE-SHORT").json()
    not_partial = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/close-short",
        json={},
        headers=auth_headers(env.manager),
    )
    assert not_partial.status_code == 409
    assert env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/receive",
        json={"quantity": 4, "received_date": str(date.today()), "client_request_key": "short-recv"},
        headers=auth_headers(env.manager),
    ).status_code == 200
    tx_count = env.db.scalar(
        select(func.count()).select_from(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
        )
    )
    balance_before = env.db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_1.id,
        )
    )
    closed = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/close-short",
        json={},
        headers=auth_headers(env.admin),
    )
    assert closed.status_code == 200
    body = closed.json()
    assert body["status"] == "RECEIVED"
    assert body["closed_at"] is not None
    assert Decimal(body["items"][0]["quantity_ordered"]) == Decimal("10")
    assert Decimal(body["items"][0]["quantity_received"]) == Decimal("4")
    assert len(body["receipts"]) == 1
    assert env.db.scalar(
        select(func.count()).select_from(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
        )
    ) == tx_count
    env.db.expire_all()
    assert env.db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_1.id,
        )
    ) == balance_before
    assert env.db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "PURCHASE_ORDER_CLOSED_SHORT"
        )
    ) == 1
    assert env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/close-short",
        json={},
        headers=auth_headers(env.admin),
    ).status_code == 409


def test_permissions_for_mutations_receiving_and_read_scoping(env):
    # Only Admin and Manager can create/change/cancel/close.
    for path, payload in [
        ("/api/v1/purchase-orders", {}),
        ("/api/v1/purchase-orders/missing/expected-date", {"expected_delivery_date": str(date.today())}),
        ("/api/v1/purchase-orders/missing/cancel", {}),
        ("/api/v1/purchase-orders/missing/close-short", {}),
    ]:
        response = env.client.post(path, json=payload, headers=auth_headers(env.officer_a))
        assert response.status_code == 403
    assert env.client.get("/api/v1/purchase-orders").status_code == 401
    assert env.client.get("/api/v1/purchase-orders/suggestion").status_code == 401

    order_a = create_order(env, reference_number="PO-A").json()
    order_b = create_order(
        env,
        user=env.admin,
        facility_id=str(env.facility_b.id),
        reference_number="PO-B",
    ).json()

    # Officer A can receive at facility A but not facility B.
    assert env.client.post(
        f"/api/v1/purchase-orders/{order_a['id']}/receive",
        json={"quantity": 2, "received_date": str(date.today()), "client_request_key": "officer-a"},
        headers=auth_headers(env.officer_a),
    ).status_code == 200
    forbidden = env.client.post(
        f"/api/v1/purchase-orders/{order_b['id']}/receive",
        json={"quantity": 2, "received_date": str(date.today()), "client_request_key": "officer-a-b"},
        headers=auth_headers(env.officer_a),
    )
    assert forbidden.status_code == 403
    assert env.db.scalar(
        select(func.count()).select_from(InventoryTransaction).where(
            InventoryTransaction.facility_id == env.facility_b.id
        )
    ) == 0
    assert env.client.post(
        f"/api/v1/purchase-orders/{order_b['id']}/receive",
        json={"quantity": 2, "received_date": str(date.today()), "client_request_key": "officer-b"},
        headers=auth_headers(env.officer_b),
    ).status_code == 200

    # Officers read only their own facility.
    listed = env.client.get("/api/v1/purchase-orders", headers=auth_headers(env.officer_a))
    assert listed.status_code == 200
    assert {item["id"] for item in listed.json()["data"]} == {order_a["id"]}
    assert env.client.get(
        f"/api/v1/purchase-orders/{order_b['id']}", headers=auth_headers(env.officer_a)
    ).status_code == 404
    assert env.client.get(
        "/api/v1/purchase-orders",
        params={"facility_id": str(env.facility_b.id)},
        headers=auth_headers(env.officer_a),
    ).status_code == 403
    assert env.client.get(
        "/api/v1/purchase-orders/suggestion",
        params={
            "facility_id": str(env.facility_b.id),
            "medicine_id": str(env.medicine_1.id),
        },
        headers=auth_headers(env.officer_a),
    ).status_code == 403


def test_receive_is_atomic_and_rolls_back_on_failure(env, monkeypatch):
    order = create_order(env, quantity=10).json()
    initial_balance = env.db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_1.id,
        )
    )

    def fail_on_receive_audit(*args, **kwargs):
        if kwargs.get("action") == "PURCHASE_ORDER_RECEIVED":
            raise RuntimeError("simulated audit failure")
        return None

    monkeypatch.setattr("app.services.ordering.log_audit_event", fail_on_receive_audit)
    response = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/receive",
        json={
            "quantity": 4,
            "received_date": str(date.today()),
            "client_request_key": "atomic-fail",
        },
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 500
    env.db.expire_all()
    assert env.db.scalar(
        select(func.count()).select_from(PurchaseOrderReceipt)
    ) == 0
    assert env.db.scalar(
        select(func.count()).select_from(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
        )
    ) == 0
    assert env.db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_1.id,
        )
    ) == initial_balance
    refreshed = env.db.get(PurchaseOrder, UUID(order["id"]))
    assert refreshed.status == PurchaseOrderStatus.CONFIRMED
    item = env.db.scalar(
        select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == refreshed.id)
    )
    assert Decimal(item.quantity_received) == Decimal("0")


def test_repeated_client_request_key_is_idempotent(env):
    order = create_order(env, quantity=10, reference_number="PO-IDEMP-1").json()
    payload = {
        "quantity": 3,
        "received_date": str(date.today()),
        "client_request_key": "same-key-1",
    }
    first = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/receive",
        json=payload,
        headers=auth_headers(env.manager),
    )
    assert first.status_code == 200
    second = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/receive",
        json=payload,
        headers=auth_headers(env.manager),
    )
    assert second.status_code == 200
    assert Decimal(second.json()["items"][0]["quantity_received"]) == Decimal("3")
    assert len(second.json()["receipts"]) == 1
    assert env.db.scalar(select(func.count()).select_from(PurchaseOrderReceipt)) == 1
    assert env.db.scalar(
        select(func.count()).select_from(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
        )
    ) == 1
    assert env.db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == env.facility_a.id,
            InventoryBalance.medicine_id == env.medicine_1.id,
        )
    ) == Decimal("33")
    assert env.db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "PURCHASE_ORDER_RECEIVED"
        )
    ) == 1

    other = create_order(env, quantity=10, reference_number="PO-IDEMP-2").json()
    conflict = env.client.post(
        f"/api/v1/purchase-orders/{other['id']}/receive",
        json=payload,
        headers=auth_headers(env.manager),
    )
    assert conflict.status_code == 409
    assert env.db.scalar(select(func.count()).select_from(PurchaseOrderReceipt)) == 1


def test_list_filters_pagination_and_overdue_flag(env):
    today = date.today()
    current = create_order(env, reference_number="PO-CURRENT").json()
    overdue_open = add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PO-OVERDUE-OPEN",
        expected=today - timedelta(days=1),
    )
    overdue_partial = add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PO-OVERDUE-PARTIAL",
        status=PurchaseOrderStatus.PARTIALLY_RECEIVED,
        received=Decimal("2"),
        expected=today - timedelta(days=2),
    )
    add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PO-OVERDUE-RECEIVED",
        status=PurchaseOrderStatus.RECEIVED,
        ordered=Decimal("5"),
        received=Decimal("5"),
        expected=today - timedelta(days=3),
    )
    add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PO-OVERDUE-CANCELLED",
        status=PurchaseOrderStatus.CANCELLED,
        expected=today - timedelta(days=3),
    )

    all_orders = env.client.get(
        "/api/v1/purchase-orders",
        params={"page": 1, "page_size": 3},
        headers=auth_headers(env.manager),
    )
    assert all_orders.status_code == 200
    body = all_orders.json()
    assert body["pagination"]["page"] == 1
    assert body["pagination"]["page_size"] == 3
    assert body["pagination"]["total"] == 5
    assert len(body["data"]) == 3
    overdue_only = env.client.get(
        "/api/v1/purchase-orders",
        params={"overdue": "true"},
        headers=auth_headers(env.manager),
    )
    assert overdue_only.status_code == 200
    assert {item["id"] for item in overdue_only.json()["data"]} == {
        str(overdue_open.id),
        str(overdue_partial.id),
    }
    for item in overdue_only.json()["data"]:
        assert item["overdue"] is True
    detail_overdue = env.client.get(
        f"/api/v1/purchase-orders/{overdue_open.id}", headers=auth_headers(env.manager)
    )
    assert detail_overdue.status_code == 200
    assert detail_overdue.json()["overdue"] is True
    detail_current = env.client.get(
        f"/api/v1/purchase-orders/{current['id']}", headers=auth_headers(env.manager)
    )
    assert detail_current.json()["overdue"] is False
    received_only = env.client.get(
        "/api/v1/purchase-orders",
        params={"status": "RECEIVED"},
        headers=auth_headers(env.manager),
    )
    assert received_only.status_code == 200
    assert len(received_only.json()["data"]) == 1
    assert received_only.json()["data"][0]["overdue"] is False


def test_supplier_performance_metrics_and_not_applicable_when_no_data(env):
    today = date.today()
    # Supplier A: full order fill 10/10, order 4 days before final receipt, late.
    order_a1 = add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PERF-A1",
        ordered=Decimal("10"),
        expected=today - timedelta(days=1),
        order_date=today - timedelta(days=4),
    )
    order_a1.supplier_name = "Supplier A"
    env.db.commit()
    assert env.client.post(
        f"/api/v1/purchase-orders/{order_a1.id}/receive",
        json={
            "quantity": 10,
            "received_date": str(today),
            "client_request_key": "perf-a1",
        },
        headers=auth_headers(env.manager),
    ).status_code == 200
    # Supplier A: close-short order fill 10/20, order 2 days before final receipt, on time.
    order_a2 = add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PERF-A2",
        ordered=Decimal("20"),
        expected=today,
        order_date=today - timedelta(days=2),
    )
    order_a2.supplier_name = "Supplier A"
    env.db.commit()
    assert env.client.post(
        f"/api/v1/purchase-orders/{order_a2.id}/receive",
        json={
            "quantity": 10,
            "received_date": str(today),
            "client_request_key": "perf-a2",
        },
        headers=auth_headers(env.manager),
    ).status_code == 200
    assert env.client.post(
        f"/api/v1/purchase-orders/{order_a2.id}/close-short",
        json={},
        headers=auth_headers(env.manager),
    ).status_code == 200
    # Supplier B has only an open order: metrics are n/a.
    order_b = add_order_row(
        env.db,
        facility_id=env.facility_a.id,
        medicine_id=env.medicine_1.id,
        actor_id=env.admin.id,
        reference="PERF-B1",
        expected=today + timedelta(days=2),
    )
    order_b.supplier_name = "Supplier B"
    env.db.commit()

    before = (
        env.db.scalar(select(func.count()).select_from(ForecastRun)),
        env.db.scalar(select(func.count()).select_from(RiskAssessment)),
    )
    response = env.client.get(
        "/api/v1/purchase-orders/supplier-performance",
        headers=auth_headers(env.manager),
    )
    assert response.status_code == 200
    rows = {row["supplier_name"]: row for row in response.json()["data"]}
    a = rows["Supplier A"]
    assert a["closed_order_count"] == 2
    assert Decimal(a["ordered_quantity"]) == Decimal("30")
    assert Decimal(a["received_quantity"]) == Decimal("20")
    assert Decimal(str(a["fill_rate"])) == Decimal("0.6667")
    assert Decimal(str(a["mean_days_to_final_receipt"])) == Decimal("3")
    assert Decimal(str(a["completed_by_expected_date_share"])) == Decimal("0.5")
    b = rows["Supplier B"]
    assert b["closed_order_count"] == 0
    assert b["fill_rate"] == "n/a"
    assert b["mean_days_to_final_receipt"] == "n/a"
    assert b["completed_by_expected_date_share"] == "n/a"
    after = (
        env.db.scalar(select(func.count()).select_from(ForecastRun)),
        env.db.scalar(select(func.count()).select_from(RiskAssessment)),
    )
    assert before == after


def test_risk_sees_only_remaining_purchase_order_quantity_after_receipt(env):
    today = date.today()
    add_forecast(
        env.db,
        env.model,
        env.facility_a.id,
        env.medicine_1.id,
        days=14,
        daily=Decimal("5"),
    )
    order = create_order(
        env,
        quantity=20,
        reference_number="PO-RISK-1",
        expected_delivery_date=str(today + timedelta(days=2)),
    ).json()
    before = generate_risk_assessment(
        env.db, env.facility_a.id, env.medicine_1.id, assessment_date=today
    )
    assert Decimal(before.incoming_stock_quantity) == Decimal("20")
    assert Decimal(before.inventory_on_hand) == Decimal("30")

    received = env.client.post(
        f"/api/v1/purchase-orders/{order['id']}/receive",
        json={
            "quantity": 8,
            "received_date": str(today),
            "client_request_key": "risk-receipt",
        },
        headers=auth_headers(env.manager),
    )
    assert received.status_code == 200
    after = generate_risk_assessment(
        env.db, env.facility_a.id, env.medicine_1.id, assessment_date=today
    )
    assert Decimal(after.inventory_on_hand) == Decimal("38")
    assert Decimal(after.incoming_stock_quantity) == Decimal("12")


def test_service_functions_can_be_used_directly(env):
    today = date.today()
    service = env.manager
    # Verify direct service calls as well as HTTP.
    order = create_purchase_order(
        env.db,
        PurchaseOrderCreate(
            facility_id=env.facility_a.id,
            medicine_id=env.medicine_1.id,
            supplier_name="Direct Supplier",
            quantity=Decimal("5"),
            reference_number="PO-DIRECT-1",
            expected_delivery_date=today + timedelta(days=1),
        ),
        service,
    )
    assert order.status == PurchaseOrderStatus.CONFIRMED
    updated = change_expected_delivery_date(
        env.db, order.id, today + timedelta(days=4), service
    )
    assert updated.expected_delivery_date == today + timedelta(days=4)
    received = receive_purchase_order(
        env.db,
        order.id,
        PurchaseOrderReceive(
            quantity=Decimal("2"),
            received_date=today,
            client_request_key="direct-receive-1",
        ),
        service,
    )
    assert received.status == PurchaseOrderStatus.PARTIALLY_RECEIVED
    closed = close_short_purchase_order(env.db, order.id, service)
    assert closed.status == PurchaseOrderStatus.RECEIVED
    assert closed.closed_at is not None
    performance = get_supplier_performance(env.db)
    assert any(row["supplier_name"] == "Direct Supplier" for row in performance)
    cancelled_order = create_purchase_order(
        env.db,
        PurchaseOrderCreate(
            facility_id=env.facility_a.id,
            medicine_id=env.medicine_1.id,
            supplier_name="Direct Supplier",
            quantity=Decimal("5"),
            reference_number="PO-DIRECT-2",
            expected_delivery_date=today + timedelta(days=1),
        ),
        service,
    )
    cancelled = cancel_purchase_order(env.db, cancelled_order.id, service)
    assert cancelled.status == PurchaseOrderStatus.CANCELLED
    with pytest.raises(HTTPException) as error:
        suggest_order_quantity(env.db, env.facility_a.id, env.medicine_1.id, today=today)
    assert error.value.status_code == 422
