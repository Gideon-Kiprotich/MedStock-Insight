"""Inventory transactions cannot be dated after the server's local today."""
from datetime import date, timedelta
from secrets import token_urlsafe

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import (
    Facility,
    InventoryBalance,
    InventoryTransaction,
    Medicine,
    Role,
    RoleCode,
    User,
)


@pytest.fixture
def api_fixture():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        facility = Facility(code="DATE-A", name="Date validation facility")
        medicine = Medicine(
            code="DATE-M",
            generic_name="Amoxicillin",
            strength="500 mg",
            dosage_form="Capsule",
            unit_of_measure="capsules",
        )
        db.add_all([facility, medicine])
        db.flush()
        role = Role(code=RoleCode.ADMINISTRATOR, name=RoleCode.ADMINISTRATOR.value)
        admin = User(
            email="admin@date.example",
            full_name="Synthetic Date Administrator",
            role=role,
            facility_id=facility.id,
            password_hash=hash_password(token_urlsafe(18)),
            is_demo_user=True,
            is_active=True,
        )
        db.add(admin)
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, db, admin, facility, medicine
        app.dependency_overrides.clear()
    engine.dispose()


def headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def record(client, user, facility, medicine, kind, quantity, transaction_date):
    return client.post(
        "/api/v1/inventory/transactions",
        headers=headers(user),
        json={
            "facility_id": str(facility.id),
            "medicine_id": str(medicine.id),
            "transaction_type": kind,
            "quantity": quantity,
            "transaction_date": str(transaction_date),
            "reference_number": "DATE-" + kind,
        },
    )


def test_future_receipt_is_rejected_without_writing_balance_or_ledger(api_fixture):
    client, db, admin, facility, medicine = api_fixture
    response = record(
        client, admin, facility, medicine, "RECEIPT", 10, date.today() + timedelta(days=1)
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Transaction date cannot be in the future"
    assert db.scalars(select(InventoryBalance)).all() == []
    assert db.scalars(select(InventoryTransaction)).all() == []


def test_future_consumption_is_rejected_without_writing_balance_or_ledger(api_fixture):
    client, db, admin, facility, medicine = api_fixture
    assert record(client, admin, facility, medicine, "RECEIPT", 20, date.today()).status_code == 201
    balance_before = db.scalar(select(InventoryBalance)).quantity_on_hand
    transactions_before = len(db.scalars(select(InventoryTransaction)).all())

    response = record(
        client, admin, facility, medicine, "CONSUMPTION", 5, date.today() + timedelta(days=1)
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Transaction date cannot be in the future"
    db.expire_all()
    assert db.scalar(select(InventoryBalance)).quantity_on_hand == balance_before
    assert len(db.scalars(select(InventoryTransaction)).all()) == transactions_before


def test_today_and_yesterday_are_accepted(api_fixture):
    client, db, admin, facility, medicine = api_fixture
    today = date.today()
    yesterday = today - timedelta(days=1)

    today_response = record(client, admin, facility, medicine, "RECEIPT", 10, today)
    yesterday_response = record(client, admin, facility, medicine, "RECEIPT", 5, yesterday)

    assert today_response.status_code == 201
    assert yesterday_response.status_code == 201
    assert today_response.json()["transaction_date"] == str(today)
    assert yesterday_response.json()["transaction_date"] == str(yesterday)
    assert db.scalar(select(InventoryBalance)).quantity_on_hand == 15
