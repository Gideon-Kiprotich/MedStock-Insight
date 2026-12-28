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
    FacilityMedicinePolicy,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    Medicine,
    MLModelVersion,
    RiskAssessment,
    RiskLevel,
    Role,
    RoleCode,
    User,
)
from app.services.risk import CALCULATION_VERSION, generate_risk_assessment


def make_assessment(
    *, days_to_breach: int | None, projected_breach_date: date | None, lead_time_days: int | None
) -> RiskAssessment:
    return RiskAssessment(
        days_to_breach=days_to_breach,
        projected_breach_date=projected_breach_date,
        lead_time_days=lead_time_days,
    )


@pytest.mark.parametrize(
    "days_to_breach,order_by_offset,lead_time,expected_too_late",
    [
        # Order-by date already passed: too late to order.
        (5, -2, 5, True),
        # Order-by date is today: not too late.
        (5, 0, 5, False),
        # Order-by date is in the future.
        (8, 3, 5, False),
        # No breach in the forecast.
        (None, None, 5, False),
        # Zero lead time with an order-by date of today is not late.
        (0, 0, 0, False),
        # Assessments saved before lead time was persisted.
        (3, -2, None, None),
    ],
)
def test_order_timing_properties(
    days_to_breach,
    order_by_offset,
    lead_time,
    expected_too_late,
):
    today = date.today()
    if order_by_offset is None or lead_time is None:
        breach_date = None if days_to_breach is None else today + timedelta(days=3)
        expected_order_by = None
    else:
        expected_order_by = today + timedelta(days=order_by_offset)
        breach_date = expected_order_by + timedelta(days=lead_time)
    assessment = make_assessment(
        days_to_breach=days_to_breach,
        projected_breach_date=breach_date,
        lead_time_days=lead_time,
    )
    assert assessment.order_by_date == expected_order_by
    assert assessment.order_too_late is expected_too_late


def test_passed_order_by_date_is_too_late_even_when_days_match_lead_time():
    today = date.today()
    assessment_date = today - timedelta(days=2)
    lead_time = 5
    assessment = make_assessment(
        days_to_breach=lead_time,
        projected_breach_date=assessment_date + timedelta(days=lead_time),
        lead_time_days=lead_time,
    )
    assert assessment.order_by_date == today - timedelta(days=2)
    assert assessment.order_too_late is True


def test_order_by_date_today_is_not_too_late():
    today = date.today()
    lead_time = 5
    assessment = make_assessment(
        days_to_breach=lead_time,
        projected_breach_date=today + timedelta(days=lead_time),
        lead_time_days=lead_time,
    )
    assert assessment.order_by_date == today
    assert assessment.order_too_late is False


def test_new_assessment_snapshots_lead_time_and_survives_policy_edit():
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    today = date.today()
    with Session(engine) as db:
        facility = Facility(code="LT-A", name="Lead Time Facility", is_active=True)
        medicine = Medicine(
            code="LT-M", generic_name="Paracetamol", unit_of_measure="tablet", is_active=True
        )
        model = MLModelVersion(
            code=ForecastModelCode.MOVING_AVERAGE_7D,
            name="Moving Average 7D",
            algorithm="Moving Average",
            version="1.0",
            is_active=True,
        )
        db.add_all([facility, medicine, model])
        db.flush()

        policy = FacilityMedicinePolicy(
            facility_id=facility.id,
            medicine_id=medicine.id,
            safety_stock=Decimal("100.00"),
            reorder_point=Decimal("200.00"),
            lead_time_days=7,
        )
        db.add(policy)
        db.add(
            InventoryBalance(
                facility_id=facility.id,
                medicine_id=medicine.id,
                quantity_on_hand=Decimal("100.00"),
            )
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
                    predicted_demand=Decimal("10.00"),
                )
            )
        db.commit()

        assessment = generate_risk_assessment(
            db, facility.id, medicine.id, assessment_date=today
        )
        breach_date = assessment.projected_breach_date
        assert assessment.lead_time_days == 7
        assert breach_date is not None
        assert assessment.order_by_date == breach_date - timedelta(days=7)
        assert assessment.order_too_late is (assessment.order_by_date < date.today())
        assert assessment.calculation_version == "1.1"
        assert CALCULATION_VERSION == "1.1"

        policy.lead_time_days = 1
        db.commit()
        db.refresh(assessment)
        assert assessment.lead_time_days == 7
        assert assessment.order_by_date == breach_date - timedelta(days=7)
        assert assessment.order_too_late is True
    engine.dispose()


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
        facility_a = Facility(code="LT-A", name="Facility A", is_active=True)
        facility_b = Facility(code="LT-B", name="Facility B", is_active=True)
        med_1 = Medicine(code="LT-1", generic_name="Medicine One", unit_of_measure="unit", is_active=True)
        med_2 = Medicine(code="LT-2", generic_name="Medicine Two", unit_of_measure="unit", is_active=True)
        med_3 = Medicine(code="LT-3", generic_name="Medicine Three", unit_of_measure="unit", is_active=True)
        model = MLModelVersion(
            code=ForecastModelCode.MOVING_AVERAGE_7D,
            name="Moving Average 7D",
            algorithm="Moving Average",
            version="1.0",
            is_active=True,
        )
        db.add_all([facility_a, facility_b, med_1, med_2, med_3, model])
        db.flush()

        admin_role = Role(code=RoleCode.ADMINISTRATOR, name="Administrator")
        officer_role = Role(code=RoleCode.INVENTORY_OFFICER, name="Inventory Officer")
        db.add_all([admin_role, officer_role])
        db.flush()
        admin = User(
            email="lt-admin@test.example",
            full_name="Admin",
            role=admin_role,
            password_hash=hash_password(token_urlsafe(18)),
            is_active=True,
        )
        officer = User(
            email="lt-officer@test.example",
            full_name="Officer",
            role=officer_role,
            facility_id=facility_a.id,
            password_hash=hash_password(token_urlsafe(18)),
            is_active=True,
        )
        db.add_all([admin, officer])
        db.flush()

        def make_run(facility: Facility, medicine: Medicine) -> ForecastRun:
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
            db.add(
                ForecastPoint(
                    forecast_run_id=run.id,
                    target_date=today + timedelta(days=1),
                    predicted_demand=Decimal("1.00"),
                )
            )
            return run

        run_a1 = make_run(facility_a, med_1)
        run_a2 = make_run(facility_a, med_2)
        run_a3 = make_run(facility_a, med_3)
        run_b1 = make_run(facility_b, med_1)

        def make_row(
            facility: Facility,
            medicine: Medicine,
            run: ForecastRun,
            *,
            risk_level: RiskLevel,
            days_to_breach: int | None,
            breach_date: date | None,
            lead_time_days: int | None,
            version: str = "1.1",
        ) -> RiskAssessment:
            assessment = RiskAssessment(
                facility_id=facility.id,
                medicine_id=medicine.id,
                forecast_run_id=run.id,
                risk_level=risk_level,
                currently_out_of_stock=False,
                days_to_breach=days_to_breach,
                projected_breach_date=breach_date,
                projected_shortage_units=Decimal("0.00"),
                inventory_on_hand=Decimal("100.00"),
                safety_stock=Decimal("20.00"),
                reorder_point=Decimal("40.00"),
                incoming_stock_quantity=Decimal("0.00"),
                forecast_horizon_days=14,
                calculation_version=version,
                lead_time_days=lead_time_days,
            )
            db.add(assessment)
            return assessment

        # HIGH: breach in 9 days with lead time 10 => too late to order.
        assessment_a1 = make_row(
            facility_a,
            med_1,
            run_a1,
            risk_level=RiskLevel.HIGH,
            days_to_breach=9,
            breach_date=today + timedelta(days=9),
            lead_time_days=10,
        )
        # HIGH: breach in 6 days with lead time 5 => can still order.
        assessment_a2 = make_row(
            facility_a,
            med_2,
            run_a2,
            risk_level=RiskLevel.HIGH,
            days_to_breach=6,
            breach_date=today + timedelta(days=6),
            lead_time_days=5,
        )
        # Pre-existing row without a lead time snapshot.
        assessment_a3 = make_row(
            facility_a,
            med_3,
            run_a3,
            risk_level=RiskLevel.LOW,
            days_to_breach=None,
            breach_date=None,
            lead_time_days=None,
            version="1.0",
        )
        # Other facility: CRITICAL and too late (officer must not see it).
        assessment_b1 = make_row(
            facility_b,
            med_1,
            run_b1,
            risk_level=RiskLevel.CRITICAL,
            days_to_breach=2,
            breach_date=today + timedelta(days=2),
            lead_time_days=5,
        )
        db.commit()
        db.refresh(assessment_a1)
        db.refresh(assessment_a2)
        db.refresh(assessment_a3)
        db.refresh(assessment_b1)

        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(
                client=client,
                today=today,
                facility_a=facility_a,
                facility_b=facility_b,
                med_1=med_1,
                med_2=med_2,
                med_3=med_3,
                assessment_a1=assessment_a1,
                assessment_a2=assessment_a2,
                assessment_a3=assessment_a3,
                assessment_b1=assessment_b1,
                admin=admin,
                officer=officer,
            )
        app.dependency_overrides.clear()
    engine.dispose()


def auth_headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def test_api_and_explanation_return_lead_time_fields(api_fixture):
    client = api_fixture.client
    headers = auth_headers(api_fixture.admin)
    today = api_fixture.today

    response = client.get("/api/v1/risk-assessments?page_size=50", headers=headers)
    assert response.status_code == 200
    items = {item["id"]: item for item in response.json()["data"]}

    a1 = items[str(api_fixture.assessment_a1.id)]
    assert a1["lead_time_days"] == 10
    assert a1["order_by_date"] == (today - timedelta(days=1)).isoformat()
    assert a1["order_too_late"] is True

    a2 = items[str(api_fixture.assessment_a2.id)]
    assert a2["lead_time_days"] == 5
    assert a2["order_by_date"] == (today + timedelta(days=1)).isoformat()
    assert a2["order_too_late"] is False

    a3 = items[str(api_fixture.assessment_a3.id)]
    assert a3["lead_time_days"] is None
    assert a3["order_by_date"] is None
    assert a3["order_too_late"] is None

    explanation = client.get(
        f"/api/v1/risk-assessments/{api_fixture.assessment_a1.id}/explanation",
        headers=headers,
    )
    assert explanation.status_code == 200
    body = explanation.json()
    assert body["lead_time_days"] == 10
    assert body["order_by_date"] == (today - timedelta(days=1)).isoformat()
    assert body["order_too_late"] is True

    old_explanation = client.get(
        f"/api/v1/risk-assessments/{api_fixture.assessment_a3.id}/explanation",
        headers=headers,
    )
    assert old_explanation.status_code == 200
    old_body = old_explanation.json()
    assert old_body["lead_time_days"] is None
    assert old_body["order_by_date"] is None
    assert old_body["order_too_late"] is None


def test_dashboard_returns_lead_time_fields_count_and_sorts_too_late_first(api_fixture):
    client = api_fixture.client
    headers = auth_headers(api_fixture.admin)
    today = api_fixture.today

    response = client.get("/api/v1/dashboard", headers=headers)
    assert response.status_code == 200
    body = response.json()

    assert body["summary"]["order_too_late_count"] == 2
    worklist = body["risk_worklist"]
    assert [item["risk_level"] for item in worklist] == ["CRITICAL", "HIGH", "HIGH", "LOW"]
    # Both HIGH items share a level; the too-late item (9 days) sorts before the
    # orderable item (6 days) even though its breach is later.
    assert worklist[0]["facility_id"] == str(api_fixture.facility_b.id)
    assert worklist[0]["order_too_late"] is True
    assert worklist[1]["medicine_id"] == str(api_fixture.med_1.id)
    assert worklist[1]["order_too_late"] is True
    assert worklist[1]["lead_time_days"] == 10
    assert worklist[1]["order_by_date"] == (today - timedelta(days=1)).isoformat()
    assert worklist[2]["medicine_id"] == str(api_fixture.med_2.id)
    assert worklist[2]["order_too_late"] is False
    assert worklist[2]["lead_time_days"] == 5
    assert worklist[2]["order_by_date"] == (today + timedelta(days=1)).isoformat()
    assert worklist[3]["facility_id"] == str(api_fixture.facility_a.id)
    assert worklist[3]["medicine_id"] == str(api_fixture.med_3.id)
    assert worklist[3]["lead_time_days"] is None
    assert worklist[3]["order_by_date"] is None
    assert worklist[3]["order_too_late"] is None


def test_officer_dashboard_count_only_includes_own_facility(api_fixture):
    client = api_fixture.client
    headers = auth_headers(api_fixture.officer)

    response = client.get("/api/v1/dashboard", headers=headers)
    assert response.status_code == 200
    body = response.json()

    assert body["summary"]["order_too_late_count"] == 1
    worklist = body["risk_worklist"]
    assert [item["facility_id"] for item in worklist] == [
        str(api_fixture.facility_a.id)
    ] * len(worklist)
    high_items = [item for item in worklist if item["risk_level"] == "HIGH"]
    assert [item["medicine_id"] for item in high_items] == [
        str(api_fixture.med_1.id),
        str(api_fixture.med_2.id),
    ]
    assert sum(1 for item in worklist if item["order_too_late"] is True) == 1
