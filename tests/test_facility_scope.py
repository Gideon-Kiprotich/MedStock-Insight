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
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    MLModelVersion,
    RiskAssessment,
    RiskLevel,
    Role,
    RoleCode,
    User,
)

LIST_PATHS = (
    "/api/v1/inventory",
    "/api/v1/inventory/transactions",
    "/api/v1/forecasts",
    "/api/v1/risk-assessments",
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
        facility_a = Facility(code="SCOPE-A", name="Facility A", transfer_eligible=True, is_active=True)
        facility_b = Facility(code="SCOPE-B", name="Facility B", transfer_eligible=True, is_active=True)
        medicine = Medicine(
            code="SCOPE-M",
            generic_name="Amoxicillin",
            strength="500 mg",
            dosage_form="Capsule",
            unit_of_measure="capsules",
            is_active=True,
        )
        model = MLModelVersion(
            code=ForecastModelCode.MOVING_AVERAGE_7D,
            name="Moving Average 7D",
            algorithm="Moving Average",
            version="1.0",
            is_active=True,
        )
        db.add_all([facility_a, facility_b, medicine, model])
        db.flush()

        roles = {}
        for code in (
            RoleCode.ADMINISTRATOR,
            RoleCode.SUPPLY_CHAIN_MANAGER,
            RoleCode.INVENTORY_OFFICER,
        ):
            role = Role(code=code, name=code.value)
            db.add(role)
            roles[code] = role
        db.flush()

        def make_user(email: str, code: RoleCode, facility: Facility | None) -> User:
            return User(
                email=email,
                full_name=email,
                role=roles[code],
                facility_id=facility.id if facility else None,
                password_hash=hash_password(token_urlsafe(18)),
                is_active=True,
            )

        admin = make_user("scope-admin@test.example", RoleCode.ADMINISTRATOR, facility_a)
        manager = make_user("scope-manager@test.example", RoleCode.SUPPLY_CHAIN_MANAGER, facility_a)
        officer = make_user("scope-officer@test.example", RoleCode.INVENTORY_OFFICER, facility_a)
        officer_no_facility = make_user(
            "scope-officer-none@test.example", RoleCode.INVENTORY_OFFICER, None
        )
        db.add_all([admin, manager, officer, officer_no_facility])
        db.flush()

        db.add_all(
            [
                InventoryBalance(
                    facility_id=facility_a.id,
                    medicine_id=medicine.id,
                    quantity_on_hand=Decimal("100.00"),
                ),
                InventoryBalance(
                    facility_id=facility_b.id,
                    medicine_id=medicine.id,
                    quantity_on_hand=Decimal("500.00"),
                ),
                InventoryTransaction(
                    facility_id=facility_a.id,
                    medicine_id=medicine.id,
                    transaction_type=InventoryTransactionType.RECEIPT,
                    quantity=Decimal("100.00"),
                    transaction_date=date.today(),
                    reference_number="A-1",
                    created_by=admin.id,
                ),
                InventoryTransaction(
                    facility_id=facility_b.id,
                    medicine_id=medicine.id,
                    transaction_type=InventoryTransactionType.RECEIPT,
                    quantity=Decimal("500.00"),
                    transaction_date=date.today(),
                    reference_number="B-1",
                    created_by=admin.id,
                ),
                FacilityMedicinePolicy(
                    facility_id=facility_a.id,
                    medicine_id=medicine.id,
                    safety_stock=Decimal("100.00"),
                    reorder_point=Decimal("200.00"),
                    lead_time_days=0,
                ),
                FacilityMedicinePolicy(
                    facility_id=facility_b.id,
                    medicine_id=medicine.id,
                    safety_stock=Decimal("10.00"),
                    reorder_point=Decimal("20.00"),
                    lead_time_days=0,
                ),
            ]
        )

        today = date.today()
        run_a = ForecastRun(
            facility_id=facility_a.id,
            medicine_id=medicine.id,
            model_version_id=model.id,
            forecast_start_date=today + timedelta(days=1),
            horizon_days=14,
            training_start_date=today - timedelta(days=89),
            training_end_date=today,
            data_points_used=90,
            status=ForecastRunStatus.COMPLETED,
        )
        run_b = ForecastRun(
            facility_id=facility_b.id,
            medicine_id=medicine.id,
            model_version_id=model.id,
            forecast_start_date=today + timedelta(days=1),
            horizon_days=14,
            training_start_date=today - timedelta(days=89),
            training_end_date=today,
            data_points_used=90,
            status=ForecastRunStatus.COMPLETED,
        )
        db.add_all([run_a, run_b])
        db.flush()
        for run in (run_a, run_b):
            for offset in range(14):
                db.add(
                    ForecastPoint(
                        forecast_run_id=run.id,
                        target_date=today + timedelta(days=1 + offset),
                        predicted_demand=Decimal("1.00"),
                    )
                )

        assessment_a = RiskAssessment(
            facility_id=facility_a.id,
            medicine_id=medicine.id,
            forecast_run_id=run_a.id,
            risk_level=RiskLevel.HIGH,
            currently_out_of_stock=False,
            days_to_breach=2,
            inventory_on_hand=Decimal("10.00"),
            safety_stock=Decimal("100.00"),
            reorder_point=Decimal("200.00"),
            projected_shortage_units=Decimal("40.00"),
            incoming_stock_quantity=Decimal("0.00"),
            forecast_horizon_days=14,
            calculation_version="risk-1.0",
        )
        assessment_b = RiskAssessment(
            facility_id=facility_b.id,
            medicine_id=medicine.id,
            forecast_run_id=run_b.id,
            risk_level=RiskLevel.LOW,
            currently_out_of_stock=False,
            days_to_breach=15,
            inventory_on_hand=Decimal("500.00"),
            safety_stock=Decimal("10.00"),
            reorder_point=Decimal("20.00"),
            projected_shortage_units=Decimal("0.00"),
            incoming_stock_quantity=Decimal("0.00"),
            forecast_horizon_days=14,
            calculation_version="risk-1.0",
        )
        db.add_all([assessment_a, assessment_b])
        db.commit()

        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(
                client=client,
                db=db,
                facility_a=facility_a,
                facility_b=facility_b,
                run_a=run_a,
                run_b=run_b,
                assessment_a=assessment_a,
                assessment_b=assessment_b,
                admin=admin,
                manager=manager,
                officer=officer,
                officer_no_facility=officer_no_facility,
            )
        app.dependency_overrides.clear()
    engine.dispose()


def headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def test_officer_lists_return_only_own_facility_and_matching_totals(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    facility_a_id = str(api_fixture.facility_a.id)
    for path in LIST_PATHS:
        response = client.get(path, headers=response_headers)
        assert response.status_code == 200, path
        body = response.json()
        assert body["pagination"]["total"] == 1, path
        assert len(body["data"]) == 1, path
        assert {item["facility_id"] for item in body["data"]} == {facility_a_id}, path


def test_officer_lists_reject_other_facility_filter_with_403(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    params = {"facility_id": str(api_fixture.facility_b.id)}
    for path in LIST_PATHS:
        assert client.get(path, headers=response_headers, params=params).status_code == 403, path


def test_officer_by_id_routes_for_other_facility_return_404(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    paths = (
        f"/api/v1/forecasts/{api_fixture.run_b.id}",
        f"/api/v1/risk-assessments/{api_fixture.assessment_b.id}",
        f"/api/v1/forecasts/{api_fixture.run_b.id}/explanation",
        f"/api/v1/risk-assessments/{api_fixture.assessment_b.id}/explanation",
    )
    for path in paths:
        assert client.get(path, headers=response_headers).status_code == 404, path


def test_officer_by_id_routes_for_own_facility_return_200(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    paths = (
        f"/api/v1/forecasts/{api_fixture.run_a.id}",
        f"/api/v1/risk-assessments/{api_fixture.assessment_a.id}",
        f"/api/v1/forecasts/{api_fixture.run_a.id}/explanation",
        f"/api/v1/risk-assessments/{api_fixture.assessment_a.id}/explanation",
    )
    for path in paths:
        assert client.get(path, headers=response_headers).status_code == 200, path


def test_officer_without_facility_gets_403_on_lists(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer_no_facility)
    for path in LIST_PATHS:
        assert client.get(path, headers=response_headers).status_code == 403, path


def test_admin_and_manager_see_both_facilities_and_can_filter_to_b(api_fixture):
    client = api_fixture.client
    facility_a_id = str(api_fixture.facility_a.id)
    facility_b_id = str(api_fixture.facility_b.id)
    params = {"facility_id": facility_b_id}
    for actor in (api_fixture.admin, api_fixture.manager):
        response_headers = headers(actor)
        for path in LIST_PATHS:
            response = client.get(path, headers=response_headers)
            assert response.status_code == 200, path
            body = response.json()
            assert body["pagination"]["total"] == 2, path
            assert {item["facility_id"] for item in body["data"]} == {
                facility_a_id,
                facility_b_id,
            }, path

            filtered = client.get(path, headers=response_headers, params=params)
            assert filtered.status_code == 200, path
            filtered_body = filtered.json()
            assert filtered_body["pagination"]["total"] == 1, path
            assert {item["facility_id"] for item in filtered_body["data"]} == {
                facility_b_id
            }, path


def test_officer_risk_explanation_hides_feasible_donor_but_admin_sees_it(api_fixture):
    client = api_fixture.client
    path = f"/api/v1/risk-assessments/{api_fixture.assessment_a.id}/explanation"

    officer_response = client.get(path, headers=headers(api_fixture.officer))
    assert officer_response.status_code == 200
    officer_body = officer_response.json()
    assert officer_body["feasible_donor_facility_id"] is None
    assert officer_body["feasible_donor_surplus"] is None

    admin_response = client.get(path, headers=headers(api_fixture.admin))
    assert admin_response.status_code == 200
    admin_body = admin_response.json()
    assert admin_body["feasible_donor_facility_id"] == str(api_fixture.facility_b.id)
    assert admin_body["feasible_donor_surplus"] is not None
