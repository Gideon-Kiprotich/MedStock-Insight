"""Phase 17b batch screen support: active-only lists, balances, dashboard, explanations, write-offs."""
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import (
    Batch,
    Facility,
    FacilityMedicinePolicy,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    Medicine,
    MLModelVersion,
    Role,
    RoleCode,
    User,
)


def _facility(db: Session, code: str, name: str) -> Facility:
    facility = Facility(code=code, name=name, is_active=True, transfer_eligible=True)
    db.add(facility)
    db.flush()
    return facility


def _medicine(db: Session, code: str = "P17B-MED") -> Medicine:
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


def _actor(db: Session, role_code: RoleCode, facility: Facility | None = None) -> User:
    role = db.scalar(select(Role).where(Role.code == role_code))
    if role is None:
        role = Role(code=role_code, name=role_code.value)
        db.add(role)
        db.flush()
    user = User(
        email=f"{role_code.value.lower()}-{uuid4()}@phase17b.example",
        full_name=f"Synthetic {role_code.value}",
        password_hash="unused-test-hash",
        role_id=role.id,
        facility_id=facility.id if facility else None,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _headers(user: User) -> dict[str, str]:
    return {
        "Authorization": "Bearer "
        + create_access_token(str(user.id), user.role.code.value)
    }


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
        facility_a = _facility(db, "P17B-A", "Phase 17b Facility A")
        facility_b = _facility(db, "P17B-B", "Phase 17b Facility B")
        medicine_a = _medicine(db, "P17B-MED-A")
        medicine_b = _medicine(db, "P17B-MED-B")
        admin = _actor(db, RoleCode.ADMINISTRATOR, facility_a)
        manager = _actor(db, RoleCode.SUPPLY_CHAIN_MANAGER, facility_a)
        officer_a = _actor(db, RoleCode.INVENTORY_OFFICER, facility_a)
        officer_b = _actor(db, RoleCode.INVENTORY_OFFICER, facility_b)
        db.add_all(
            [
                InventoryBalance(
                    facility_id=facility_a.id,
                    medicine_id=medicine_a.id,
                    quantity_on_hand=Decimal("100"),
                ),
                InventoryBalance(
                    facility_id=facility_b.id,
                    medicine_id=medicine_a.id,
                    quantity_on_hand=Decimal("50"),
                ),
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
                    batch_number="A-EXPIRED-EMPTY",
                    expiry_date=today - timedelta(days=2),
                    quantity=Decimal("0"),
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
                    batch_number="A-NEAR-EMPTY",
                    expiry_date=today + timedelta(days=31),
                    quantity=Decimal("0"),
                ),
                Batch(
                    facility_id=facility_a.id,
                    medicine_id=medicine_a.id,
                    batch_number="A-FAR",
                    expiry_date=today + timedelta(days=200),
                    quantity=Decimal("5"),
                ),
                Batch(
                    facility_id=facility_a.id,
                    medicine_id=medicine_a.id,
                    batch_number="A-VALID",
                    expiry_date=today + timedelta(days=40),
                    quantity=Decimal("20"),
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
        db.add(
            FacilityMedicinePolicy(
                facility_id=facility_a.id,
                medicine_id=medicine_a.id,
                safety_stock=Decimal("20"),
                reorder_point=Decimal("20"),
                lead_time_days=0,
            )
        )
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
            facility_id=facility_a.id,
            medicine_id=medicine_a.id,
            model_version_id=model.id,
            forecast_start_date=today + timedelta(days=1),
            horizon_days=1,
            training_start_date=today - timedelta(days=30),
            training_end_date=today,
            data_points_used=30,
            status=ForecastRunStatus.COMPLETED,
        )
        db.add(run)
        db.flush()
        db.add(
            ForecastPoint(
                forecast_run_id=run.id,
                target_date=today + timedelta(days=1),
                predicted_demand=Decimal("5"),
            )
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
                "admin": admin,
                "manager": manager,
                "officer_a": officer_a,
                "officer_b": officer_b,
            }
        app.dependency_overrides.clear()
    engine.dispose()


def test_batches_list_excludes_zero_quantity_batches_from_data_and_total(api_env):
    client = api_env["client"]
    manager = _headers(api_env["manager"])

    response = client.get(
        "/api/v1/batches",
        params={"expiring_within_days": 90},
        headers=manager,
    )
    assert response.status_code == 200
    body = response.json()
    assert {row["batch_number"] for row in body["data"]} == {
        "A-NEAR",
        "A-VALID",
        "B-NEAR",
        "A-MED-B",
    }
    assert body["pagination"]["total"] == 4
    assert all(Decimal(str(row["quantity"])) > 0 for row in body["data"])

    expired = client.get(
        "/api/v1/batches",
        params={"expired": "true"},
        headers=manager,
    )
    assert expired.status_code == 200
    expired_body = expired.json()
    assert [row["batch_number"] for row in expired_body["data"]] == ["A-EXPIRED"]
    assert expired_body["pagination"]["total"] == 1


def test_inventory_balances_expose_expired_and_usable_with_officer_scoping(api_env):
    client = api_env["client"]
    params = {
        "facility_id": str(api_env["facility_a"].id),
        "medicine_id": str(api_env["medicine_a"].id),
    }

    response = client.get("/api/v1/inventory", params=params, headers=_headers(api_env["manager"]))
    assert response.status_code == 200
    row = response.json()["data"][0]
    assert Decimal(str(row["quantity_on_hand"])) == Decimal("100")
    assert Decimal(str(row["expired_quantity"])) == Decimal("10")
    assert Decimal(str(row["usable_quantity"])) == Decimal("90")

    officer = _headers(api_env["officer_a"])
    own = client.get("/api/v1/inventory", headers=officer)
    assert own.status_code == 200
    own_rows = own.json()["data"]
    assert all(row["facility_id"] == str(api_env["facility_a"].id) for row in own_rows)
    own_row = next(
        item
        for item in own_rows
        if item["medicine_id"] == str(api_env["medicine_a"].id)
    )
    assert Decimal(str(own_row["expired_quantity"])) == Decimal("10")
    assert Decimal(str(own_row["usable_quantity"])) == Decimal("90")

    other = client.get(
        "/api/v1/inventory",
        params={"facility_id": str(api_env["facility_b"].id)},
        headers=officer,
    )
    assert other.status_code == 403


def test_dashboard_batch_counts_use_positive_quantities_and_officer_scope(api_env):
    client = api_env["client"]
    manager = _headers(api_env["manager"])

    response = client.get("/api/v1/dashboard", headers=manager)
    assert response.status_code == 200
    summary = response.json()["summary"]
    assert summary["expired_batches_count"] == 1
    assert summary["expiring_soon_batches_count"] == 4

    by_medicine = client.get(
        "/api/v1/dashboard",
        params={"medicine_id": str(api_env["medicine_b"].id)},
        headers=manager,
    )
    assert by_medicine.status_code == 200
    med_summary = by_medicine.json()["summary"]
    assert med_summary["expired_batches_count"] == 0
    assert med_summary["expiring_soon_batches_count"] == 1

    by_facility = client.get(
        "/api/v1/dashboard",
        params={"facility_id": str(api_env["facility_b"].id)},
        headers=manager,
    )
    assert by_facility.status_code == 200
    fac_summary = by_facility.json()["summary"]
    assert fac_summary["expired_batches_count"] == 0
    assert fac_summary["expiring_soon_batches_count"] == 1

    officer = _headers(api_env["officer_a"])
    scoped = client.get("/api/v1/dashboard", headers=officer)
    assert scoped.status_code == 200
    scoped_summary = scoped.json()["summary"]
    assert scoped_summary["expired_batches_count"] == 1
    assert scoped_summary["expiring_soon_batches_count"] == 3

    forbidden = client.get(
        "/api/v1/dashboard",
        params={"facility_id": str(api_env["facility_b"].id)},
        headers=officer,
    )
    assert forbidden.status_code == 403


def test_risk_explanation_exposes_expired_quantity(api_env):
    client = api_env["client"]
    created = client.post(
        "/api/v1/risk-assessments/generate",
        json={
            "facility_id": str(api_env["facility_a"].id),
            "medicine_id": str(api_env["medicine_a"].id),
        },
        headers=_headers(api_env["admin"]),
    )
    assert created.status_code == 201, created.text
    assessment_id = created.json()["id"]

    explanation = client.get(
        f"/api/v1/risk-assessments/{assessment_id}/explanation",
        headers=_headers(api_env["manager"]),
    )
    assert explanation.status_code == 200
    body = explanation.json()
    assert Decimal(str(body["current_stock"])) == Decimal("100")
    assert Decimal(str(body["expired_quantity"])) == Decimal("10")


def test_write_off_role_and_officer_facility_scoping(api_env):
    client = api_env["client"]
    today = api_env["today"]
    db = api_env["db"]
    expired_batch = db.scalar(select(Batch).where(Batch.batch_number == "A-EXPIRED"))
    near_batch_b = db.scalar(select(Batch).where(Batch.batch_number == "B-NEAR"))
    payload = {
        "facility_id": str(api_env["facility_a"].id),
        "medicine_id": str(api_env["medicine_a"].id),
        "transaction_type": "ADJUSTMENT_OUT",
        "quantity": "4",
        "transaction_date": today.isoformat(),
        "batch_id": str(expired_batch.id),
        "notes": "Expired stock write-off",
    }

    manager = client.post(
        "/api/v1/inventory/transactions",
        json=payload,
        headers=_headers(api_env["manager"]),
    )
    assert manager.status_code == 403

    wrong_facility = client.post(
        "/api/v1/inventory/transactions",
        json=payload,
        headers=_headers(api_env["officer_b"]),
    )
    assert wrong_facility.status_code == 403

    officer = client.post(
        "/api/v1/inventory/transactions",
        json=payload,
        headers=_headers(api_env["officer_a"]),
    )
    assert officer.status_code == 201, officer.text
    assert officer.json()["transaction_type"] == "ADJUSTMENT_OUT"
    db.expire_all()
    assert Decimal(db.get(Batch, expired_batch.id).quantity) == Decimal("6")

    too_much = client.post(
        "/api/v1/inventory/transactions",
        json={**payload, "quantity": "999"},
        headers=_headers(api_env["officer_a"]),
    )
    assert too_much.status_code == 409
    assert "Insufficient batch quantity" in too_much.json()["detail"]

    admin_other = client.post(
        "/api/v1/inventory/transactions",
        json={
            "facility_id": str(api_env["facility_b"].id),
            "medicine_id": str(api_env["medicine_a"].id),
            "transaction_type": "ADJUSTMENT_OUT",
            "quantity": "2",
            "transaction_date": today.isoformat(),
            "batch_id": str(near_batch_b.id),
        },
        headers=_headers(api_env["admin"]),
    )
    assert admin_other.status_code == 201, admin_other.text
    db.expire_all()
    assert Decimal(db.get(Batch, near_batch_b.id).quantity) == Decimal("5")
