from datetime import date, timedelta
from decimal import Decimal
from secrets import token_urlsafe
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import (
    Facility,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    Medicine,
    MLModelVersion,
    RiskAssessment,
    RiskLevel,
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
    today = date.today()
    with Session(engine) as db:
        facility = Facility(code="OT-API", name="API Facility", is_active=True)
        medicine = Medicine(
            code="OT-API-M", generic_name="Paracetamol", unit_of_measure="unit"
        )
        model = MLModelVersion(
            code=ForecastModelCode.MOVING_AVERAGE_7D,
            name="Moving Average 7D",
            algorithm="Moving Average",
            version="1.0",
            is_active=True,
        )
        role = Role(code=RoleCode.ADMINISTRATOR, name="Administrator")
        admin = User(
            email="ot-admin@test.example",
            full_name="Admin",
            role=role,
            password_hash=hash_password(token_urlsafe(18)),
            is_active=True,
        )
        db.add_all([facility, medicine, model, role, admin])
        db.flush()
        run = ForecastRun(
            facility_id=facility.id,
            medicine_id=medicine.id,
            model_version_id=model.id,
            forecast_start_date=today + timedelta(days=1),
            horizon_days=2,
            training_start_date=today - timedelta(days=30),
            training_end_date=today,
            data_points_used=30,
            status=ForecastRunStatus.COMPLETED,
        )
        db.add(run)
        db.flush()
        for offset in range(2):
            db.add(
                ForecastPoint(
                    forecast_run_id=run.id,
                    target_date=today + timedelta(days=1 + offset),
                    predicted_demand=Decimal("15"),
                )
            )
        assessment = RiskAssessment(
            facility_id=facility.id,
            medicine_id=medicine.id,
            forecast_run_id=run.id,
            risk_level=RiskLevel.HIGH,
            currently_out_of_stock=False,
            days_to_breach=6,
            projected_breach_date=today + timedelta(days=6),
            projected_shortage_units=Decimal("0"),
            inventory_on_hand=Decimal("100"),
            safety_stock=Decimal("20"),
            reorder_point=Decimal("40"),
            incoming_stock_quantity=Decimal("10"),
            transfer_in_quantity=Decimal("20"),
            transfer_out_quantity=Decimal("5"),
            forecast_horizon_days=2,
            calculation_version="1.2",
            lead_time_days=3,
        )
        legacy = RiskAssessment(
            facility_id=facility.id,
            medicine_id=medicine.id,
            forecast_run_id=run.id,
            risk_level=RiskLevel.HIGH,
            currently_out_of_stock=False,
            days_to_breach=6,
            projected_breach_date=today + timedelta(days=6),
            projected_shortage_units=Decimal("0"),
            inventory_on_hand=Decimal("100"),
            safety_stock=Decimal("20"),
            reorder_point=Decimal("40"),
            incoming_stock_quantity=Decimal("10"),
            forecast_horizon_days=2,
            calculation_version="1.1",
        )
        db.add_all([assessment, legacy])
        db.commit()
        db.refresh(assessment)
        db.refresh(legacy)
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(
                client=client,
                admin=admin,
                assessment=assessment,
                legacy=legacy,
            )
        app.dependency_overrides.clear()
    engine.dispose()


def auth_headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def test_risk_api_and_explanation_return_transfer_fields(api_fixture):
    headers = auth_headers(api_fixture.admin)
    assessment = api_fixture.assessment
    detail = api_fixture.client.get(
        f"/api/v1/risk-assessments/{assessment.id}", headers=headers
    )
    assert detail.status_code == 200
    body = detail.json()
    assert Decimal(str(body["transfer_in_quantity"])) == Decimal("20")
    assert Decimal(str(body["transfer_out_quantity"])) == Decimal("5")
    assert body["calculation_version"] == "1.2"

    listed = api_fixture.client.get("/api/v1/risk-assessments", headers=headers)
    assert listed.status_code == 200
    items = {row["id"]: row for row in listed.json()["data"]}
    assert Decimal(str(items[str(assessment.id)]["transfer_in_quantity"])) == Decimal("20")

    explanation = api_fixture.client.get(
        f"/api/v1/risk-assessments/{assessment.id}/explanation", headers=headers
    )
    assert explanation.status_code == 200
    explanation_body = explanation.json()
    assert Decimal(str(explanation_body["transfer_in_quantity"])) == Decimal("20")
    assert Decimal(str(explanation_body["transfer_out_quantity"])) == Decimal("5")
    assert Decimal(str(explanation_body["projected_inventory"])) == Decimal("95")


def test_legacy_risk_api_exposes_null_transfer_fields_without_changing_projection(api_fixture):
    headers = auth_headers(api_fixture.admin)
    legacy = api_fixture.legacy
    detail = api_fixture.client.get(
        f"/api/v1/risk-assessments/{legacy.id}", headers=headers
    )
    assert detail.status_code == 200
    body = detail.json()
    assert body["transfer_in_quantity"] is None
    assert body["transfer_out_quantity"] is None

    explanation = api_fixture.client.get(
        f"/api/v1/risk-assessments/{legacy.id}/explanation", headers=headers
    )
    assert explanation.status_code == 200
    explanation_body = explanation.json()
    assert explanation_body["transfer_in_quantity"] is None
    assert explanation_body["transfer_out_quantity"] is None
    assert Decimal(str(explanation_body["projected_inventory"])) == Decimal("80")
