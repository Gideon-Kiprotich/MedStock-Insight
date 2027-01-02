"""Concurrent date-based alert sync on a disposable PostgreSQL schema."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from secrets import token_urlsafe
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.base import Base
from app.models.core import (
    Alert,
    AlertStatus,
    AlertType,
    Batch,
    Facility,
    Medicine,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    Role,
    RoleCode,
    User,
)
from app.services.alerts import sync_date_alerts


@pytest.fixture
def pg_alerts():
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
    try:
        with Session(engine) as db:
            role = Role(code=RoleCode.ADMINISTRATOR, name="Administrator")
            actor = User(
                email="alerts-pg@test.example",
                full_name="Alert PG Administrator",
                password_hash=hash_password(token_urlsafe(18)),
                role=role,
                is_active=True,
            )
            facility = Facility(code="PG-ALERT", name="Synthetic PG Alert Facility", is_active=True)
            medicine = Medicine(code="PG-ALERT-MED", generic_name="Paracetamol", is_active=True)
            db.add_all([role, actor, facility, medicine])
            db.flush()
            db.add(
                Batch(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    batch_number="PG-ALERT-B1",
                    expiry_date=date.today() - timedelta(days=1),
                    quantity=Decimal("5"),
                )
            )
            order = PurchaseOrder(
                facility_id=facility.id,
                supplier_name="Synthetic Supplier",
                expected_delivery_date=date.today() - timedelta(days=1),
                status=PurchaseOrderStatus.CONFIRMED,
                reference_number="PG-ALERT-PO-1",
                order_date=date.today() - timedelta(days=5),
                created_by=actor.id,
            )
            db.add(order)
            db.flush()
            db.add(
                PurchaseOrderItem(
                    purchase_order_id=order.id,
                    medicine_id=medicine.id,
                    quantity_ordered=Decimal("10"),
                    quantity_received=Decimal("0"),
                )
            )
            db.commit()
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def test_two_concurrent_date_syncs_do_not_create_duplicate_alerts(pg_alerts):
    engine = pg_alerts
    barrier = Barrier(2)

    def worker(_):
        with Session(engine) as db:
            barrier.wait(timeout=10)
            sync_date_alerts(db, today=date.today())
            return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, range(2)))

    assert results == ["ok", "ok"]
    with Session(engine) as db:
        total = db.scalar(select(func.count()).select_from(Alert))
        assert total == 2
        assert db.scalar(
            select(func.count())
            .select_from(Alert)
            .where(Alert.alert_type == AlertType.EXPIRY)
        ) == 1
        assert db.scalar(
            select(func.count())
            .select_from(Alert)
            .where(Alert.alert_type == AlertType.ORDER_OVERDUE)
        ) == 1
        assert db.scalar(
            select(func.count())
            .select_from(Alert)
            .where(Alert.status != AlertStatus.RESOLVED)
        ) == 2
