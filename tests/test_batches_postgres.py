"""Concurrent batch consumption against a disposable PostgreSQL schema."""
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
    Batch,
    BatchMovement,
    Facility,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    Role,
    RoleCode,
    User,
)
from app.schemas.inventory import InventoryTransactionCreate
from app.services.inventory import record_inventory_transaction


@pytest.fixture
def pg_batches():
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
        role = Role(code=RoleCode.ADMINISTRATOR, name="Administrator")
        actor = User(
            email="batches-pg@test.example",
            full_name="Batch PG Administrator",
            password_hash=token_urlsafe(24),
            role=role,
            is_active=True,
        )
        facility = Facility(code="PG-BATCH", name="Synthetic PG Batch Facility", is_active=True)
        medicine = Medicine(code="PG-BATCH-MED", generic_name="Paracetamol", is_active=True)
        db.add_all([role, actor, facility, medicine])
        db.flush()
        db.add_all(
            [
                InventoryBalance(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    quantity_on_hand=Decimal("10"),
                ),
                Batch(
                    facility_id=facility.id,
                    medicine_id=medicine.id,
                    batch_number="PG-B1",
                    expiry_date=date.today() + timedelta(days=30),
                    quantity=Decimal("10"),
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


def test_two_concurrent_consumptions_serialize_on_batch_and_balance(pg_batches):
    engine, facility_id, medicine_id, actor_id = pg_batches
    barrier = Barrier(2)

    def worker(_):
        with Session(engine) as db:
            actor = db.get(User, actor_id)
            barrier.wait(timeout=10)
            try:
                record_inventory_transaction(
                    db,
                    InventoryTransactionCreate(
                        facility_id=facility_id,
                        medicine_id=medicine_id,
                        transaction_type=InventoryTransactionType.CONSUMPTION,
                        quantity=Decimal("6"),
                        transaction_date=date.today(),
                    ),
                    actor,
                )
                return 201
            except HTTPException as exc:
                db.rollback()
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(worker, range(2)))

    assert statuses == [201, 409]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(InventoryTransaction)) == 1
        assert db.scalar(select(func.count()).select_from(BatchMovement)) == 1
        assert db.scalar(select(InventoryBalance.quantity_on_hand)) == Decimal("4")
        batch = db.scalar(select(Batch))
        assert Decimal(batch.quantity) == Decimal("4")
        movement = db.scalar(select(BatchMovement))
        assert movement.batch_id == batch.id
        assert Decimal(movement.quantity) == Decimal("-6")
