"""Concurrent receipt locking against a disposable PostgreSQL schema."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from secrets import token_urlsafe
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderReceipt,
    PurchaseOrderStatus,
    Role,
    RoleCode,
    User,
)
from app.schemas.ordering import PurchaseOrderCreate, PurchaseOrderReceive
from app.services.ordering import create_purchase_order, receive_purchase_order


@pytest.fixture
def pg_ordering():
    url = os.environ.get("MEDSTOCK_POSTGRES_TEST_URL")
    if not url:
        pytest.skip("Requires explicitly supplied disposable PostgreSQL URL")
    parsed = make_url(url)
    assert parsed.host in {"127.0.0.1", "localhost"} and parsed.database.startswith("phase11_")
    admin = create_engine(url)
    schema = "test_" + uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        role = Role(code=RoleCode.SUPPLY_CHAIN_MANAGER, name="Supply Chain Manager")
        actor = User(
            email="ordering-pg@test.example",
            full_name="Ordering PG Manager",
            password_hash=token_urlsafe(24),
            role=role,
            is_active=True,
        )
        facility = Facility(code="PG-ORD", name="Synthetic PG Facility", is_active=True)
        medicine = Medicine(code="PG-MED", generic_name="Paracetamol", is_active=True)
        db.add_all([role, actor, facility, medicine])
        db.flush()
        db.add_all(
            [
                FacilityMedicinePolicy(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    safety_stock=Decimal("10"),
                    reorder_point=Decimal("20"),
                    lead_time_days=5,
                ),
                InventoryBalance(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    quantity_on_hand=Decimal("0"),
                ),
            ]
        )
        db.commit()
        ids = (facility.id, medicine.id, actor.id)
    try:
        yield engine, *ids
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def _create_order(engine, facility_id, medicine_id, actor_id, reference):
    with Session(engine) as db:
        actor = db.get(User, actor_id)
        order = create_purchase_order(
            db,
            PurchaseOrderCreate(
                facility_id=facility_id,
                medicine_id=medicine_id,
                supplier_name="Concurrent Supplier",
                quantity=Decimal("10"),
                reference_number=reference,
                expected_delivery_date=date.today() + timedelta(days=1),
            ),
            actor,
        )
        return order.id


def test_two_concurrent_receipts_with_same_key_record_stock_once(pg_ordering):
    engine, facility_id, medicine_id, actor_id = pg_ordering
    order_id = _create_order(engine, facility_id, medicine_id, actor_id, "PO-PG-SAME")
    barrier = Barrier(2)

    def worker(_):
        with Session(engine) as db:
            db.get(PurchaseOrder, order_id)
            actor = db.get(User, actor_id)
            barrier.wait(timeout=10)
            result = receive_purchase_order(
                db,
                order_id,
                PurchaseOrderReceive(
                    quantity=Decimal("4"),
                    received_date=date.today(),
                    client_request_key="pg-same-key",
                ),
                actor,
            )
            return result.status.value

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(worker, range(2)))
    assert statuses == ["PARTIALLY_RECEIVED", "PARTIALLY_RECEIVED"]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(PurchaseOrderReceipt)) == 1
        assert db.scalar(
            select(func.count()).select_from(InventoryTransaction).where(
                InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
            )
        ) == 1
        assert db.scalar(select(InventoryBalance.quantity_on_hand)) == Decimal("4")
        item = db.scalar(select(PurchaseOrderItem))
        assert Decimal(item.quantity_received) == Decimal("4")
        order = db.get(PurchaseOrder, order_id)
        assert order.status == PurchaseOrderStatus.PARTIALLY_RECEIVED


def test_two_concurrent_receipts_cannot_over_receive_order(pg_ordering):
    engine, facility_id, medicine_id, actor_id = pg_ordering
    order_id = _create_order(engine, facility_id, medicine_id, actor_id, "PO-PG-OVER")
    barrier = Barrier(2)

    def worker(key):
        with Session(engine) as db:
            db.get(PurchaseOrder, order_id)
            actor = db.get(User, actor_id)
            barrier.wait(timeout=10)
            try:
                receive_purchase_order(
                    db,
                    order_id,
                    PurchaseOrderReceive(
                        quantity=Decimal("7"),
                        received_date=date.today(),
                        client_request_key=key,
                    ),
                    actor,
                )
                return 200
            except HTTPException as exc:
                db.rollback()
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(worker, ["pg-key-1", "pg-key-2"]))
    assert statuses == [200, 409]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(PurchaseOrderReceipt)) == 1
        assert db.scalar(
            select(func.count()).select_from(InventoryTransaction).where(
                InventoryTransaction.transaction_type == InventoryTransactionType.RECEIPT
            )
        ) == 1
        assert db.scalar(select(InventoryBalance.quantity_on_hand)) == Decimal("7")
        item = db.scalar(select(PurchaseOrderItem))
        assert Decimal(item.quantity_received) == Decimal("7")
        order = db.get(PurchaseOrder, order_id)
        assert order.status == PurchaseOrderStatus.PARTIALLY_RECEIVED
