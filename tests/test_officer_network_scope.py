from datetime import date, datetime, timedelta, timezone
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
    AuditLog,
    Facility,
    FacilityMedicinePolicy,
    ForecastModelCode,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    Medicine,
    MLModelVersion,
    RedistributionRecommendation,
    RedistributionRecommendationStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RiskAssessment,
    RiskLevel,
    Role,
    RoleCode,
    User,
)

PAIR_NAMES = ("A-B", "C-A", "B-C")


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
        facility_c = Facility(code="SCOPE-C", name="Facility C", transfer_eligible=True, is_active=True)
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
        db.add_all([facility_a, facility_b, facility_c, medicine, model])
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

        admin = make_user("network-admin@test.example", RoleCode.ADMINISTRATOR, facility_a)
        manager = make_user("network-manager@test.example", RoleCode.SUPPLY_CHAIN_MANAGER, facility_a)
        officer = make_user("network-officer@test.example", RoleCode.INVENTORY_OFFICER, facility_a)
        db.add_all([admin, manager, officer])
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

        db.add_all(
            [
                RiskAssessment(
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
                ),
                RiskAssessment(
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
                ),
            ]
        )

        facility_by_pair = {
            "A-B": (facility_a, facility_b),
            "C-A": (facility_c, facility_a),
            "B-C": (facility_b, facility_c),
        }
        now = datetime.now(timezone.utc)
        recommendations = {}
        transfers = {}
        for name in PAIR_NAMES:
            source, destination = facility_by_pair[name]
            recommendation = RedistributionRecommendation(
                source_facility_id=source.id,
                destination_facility_id=destination.id,
                medicine_id=medicine.id,
                status=RedistributionRecommendationStatus.PENDING_REVIEW,
                planning_horizon_days=14,
                source_surplus_units=Decimal("50.00"),
                destination_shortage_units=Decimal("40.00"),
                recommended_quantity=Decimal("30.00"),
                source_inventory_before=Decimal("200.00"),
                destination_inventory_before=Decimal("10.00"),
                source_safety_stock=Decimal("50.00"),
                destination_safety_stock=Decimal("100.00"),
                source_projected_end_inventory=Decimal("170.00"),
                destination_projected_end_inventory=Decimal("50.00"),
                constraint_results={"recommendation_feasible": True},
                expires_at=now + timedelta(hours=24),
                created_by=admin.id,
            )
            db.add(recommendation)
            db.flush()
            transfer = RedistributionTransfer(
                recommendation_id=recommendation.id,
                source_facility_id=source.id,
                destination_facility_id=destination.id,
                medicine_id=medicine.id,
                quantity=Decimal("30.00"),
                status=RedistributionTransferStatus.IN_TRANSIT,
                approved_by=admin.id,
                approved_at=now,
            )
            db.add(transfer)
            db.flush()
            recommendations[name] = recommendation
            transfers[name] = transfer

        db.add_all(
            [
                AuditLog(
                    user_id=officer.id,
                    action="OFFICER_ACTION",
                    entity_type="FACILITY",
                    entity_id=facility_a.id,
                    new_state={"note": "officer"},
                ),
                AuditLog(
                    user_id=admin.id,
                    action="ADMIN_ACTION",
                    entity_type="FACILITY",
                    entity_id=facility_b.id,
                    new_state={"note": "admin"},
                ),
            ]
        )
        db.commit()

        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(
                client=client,
                db=db,
                facility_a=facility_a,
                facility_b=facility_b,
                facility_c=facility_c,
                medicine=medicine,
                run_a=run_a,
                run_b=run_b,
                recommendations=recommendations,
                transfers=transfers,
                admin=admin,
                manager=manager,
                officer=officer,
            )
        app.dependency_overrides.clear()
    engine.dispose()


def headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def facility_pairs(items: list[dict]) -> set[tuple[str, str]]:
    return {(item["source_facility_id"], item["destination_facility_id"]) for item in items}


def assert_scenario_redacted(body: dict) -> None:
    assert body["context"]["donors"] == []
    assert body["context"]["excluded_donors"] == []
    for section in ("baseline", "scenario"):
        result = body[section]
        assert result["feasible_donor"] is None
        assert result["feasible_donor_id"] is None
        assert result["redistribution_feasible"] is False
        assert result["recommended_quantity"] == 0
    assert body["differences"]["recommended_quantity"] == 0
    assert body["differences"]["feasible_donor"] == "Unchanged"
    assert body["explanations"][-1] == "Donor suggestions are not shown to Inventory Officers."


def test_officer_lists_show_only_related_recommendations_and_transfers(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    expected_pairs = {
        (str(api_fixture.facility_a.id), str(api_fixture.facility_b.id)),
        (str(api_fixture.facility_c.id), str(api_fixture.facility_a.id)),
    }
    for path in (
        "/api/v1/redistributions/recommendations",
        "/api/v1/transfers",
    ):
        response = client.get(path, headers=response_headers)
        assert response.status_code == 200
        body = response.json()
        assert body["pagination"]["total"] == 2
        assert len(body["data"]) == 2
        assert facility_pairs(body["data"]) == expected_pairs


def test_officer_gets_404_for_unrelated_recommendation_transfer_and_explanation(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    recommendation = api_fixture.recommendations["B-C"]
    transfer = api_fixture.transfers["B-C"]
    for path in (
        f"/api/v1/redistributions/recommendations/{recommendation.id}",
        f"/api/v1/redistributions/recommendations/{recommendation.id}/explanation",
        f"/api/v1/transfers/{transfer.id}",
    ):
        assert client.get(path, headers=response_headers).status_code == 404


def test_officer_gets_200_for_related_recommendation_and_transfer_by_id(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    for name in ("A-B", "C-A"):
        recommendation = api_fixture.recommendations[name]
        transfer = api_fixture.transfers[name]
        for path in (
            f"/api/v1/redistributions/recommendations/{recommendation.id}",
            f"/api/v1/redistributions/recommendations/{recommendation.id}/explanation",
            f"/api/v1/transfers/{transfer.id}",
        ):
            assert client.get(path, headers=response_headers).status_code == 200, (name, path)


def test_officer_dashboard_is_scoped_and_rejects_another_facility(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    response = client.get("/api/v1/dashboard", headers=response_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["facilities_count"] == 1
    assert {item["facility_code"] for item in body["facility_summaries"]} == {"SCOPE-A"}

    other = client.get(
        "/api/v1/dashboard",
        headers=response_headers,
        params={"facility_id": str(api_fixture.facility_b.id)},
    )
    assert other.status_code == 403


def test_officer_audit_shows_only_own_entries_and_rejects_other_user_filter(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    response = client.get("/api/v1/audit", headers=response_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"]["total"] == 1
    assert [item["user_id"] for item in body["data"]] == [str(api_fixture.officer.id)]

    other = client.get(
        "/api/v1/audit",
        headers=response_headers,
        params={"user_id": str(api_fixture.admin.id)},
    )
    assert other.status_code == 403


def test_officer_gets_403_on_network_wide_endpoints(api_fixture):
    client = api_fixture.client
    response_headers = headers(api_fixture.officer)
    params = {"medicine_id": str(api_fixture.medicine.id)}
    paths = (
        "/api/v1/redistributions/inventory/surplus",
        "/api/v1/redistributions/inventory/shortages",
        "/api/v1/forecast-evaluation",
        "/api/v1/forecast-evaluation/aggregate",
        "/api/v1/decision-analytics",
    )
    for path in paths:
        response = client.get(path, headers=response_headers, params=params)
        assert response.status_code == 403, path


def test_officer_scenario_for_other_facility_post_403_get_404(api_fixture):
    client = api_fixture.client
    payload = {
        "facility_id": str(api_fixture.facility_b.id),
        "medicine_id": str(api_fixture.medicine.id),
    }
    created = client.post("/api/v1/scenarios", headers=headers(api_fixture.admin), json=payload)
    assert created.status_code == 200
    scenario_id = created.json()["id"]

    officer_headers = headers(api_fixture.officer)
    assert client.post("/api/v1/scenarios", headers=officer_headers, json=payload).status_code == 403
    assert client.get(f"/api/v1/scenarios/{scenario_id}", headers=officer_headers).status_code == 404


def test_officer_scenario_responses_are_redacted_without_changing_saved_record(api_fixture):
    client = api_fixture.client
    admin_headers = headers(api_fixture.admin)
    officer_headers = headers(api_fixture.officer)
    payload = {
        "facility_id": str(api_fixture.facility_a.id),
        "medicine_id": str(api_fixture.medicine.id),
        "demand_adjustment_pct": 50,
    }
    created = client.post("/api/v1/scenarios", headers=admin_headers, json=payload)
    assert created.status_code == 200
    admin_body = created.json()
    assert any(
        donor["facility_id"] == str(api_fixture.facility_b.id)
        for donor in admin_body["context"]["donors"]
    )
    assert admin_body["context"]["excluded_donors"]
    assert admin_body["baseline"]["feasible_donor_id"] == str(api_fixture.facility_b.id)
    assert admin_body["baseline"]["redistribution_feasible"] is True
    assert float(admin_body["baseline"]["recommended_quantity"]) > 0
    assert float(admin_body["differences"]["recommended_quantity"]) != 0

    scenario_id = admin_body["id"]
    officer_get = client.get(f"/api/v1/scenarios/{scenario_id}", headers=officer_headers)
    assert officer_get.status_code == 200
    assert_scenario_redacted(officer_get.json())

    officer_post = client.post("/api/v1/scenarios", headers=officer_headers, json=payload)
    assert officer_post.status_code == 200
    officer_body = officer_post.json()
    assert_scenario_redacted(officer_body)

    saved = client.get(f"/api/v1/scenarios/{officer_body['id']}", headers=admin_headers)
    assert saved.status_code == 200
    saved_body = saved.json()
    assert saved_body["context"]["donors"]
    assert saved_body["context"]["excluded_donors"]
    assert saved_body["baseline"]["feasible_donor_id"] == str(api_fixture.facility_b.id)
    assert saved_body["differences"]["feasible_donor"] != "Unchanged" or float(
        saved_body["differences"]["recommended_quantity"]
    ) != 0


def test_admin_and_manager_see_all_network_rows_and_audit(api_fixture):
    client = api_fixture.client
    expected_pairs = {
        (str(api_fixture.facility_a.id), str(api_fixture.facility_b.id)),
        (str(api_fixture.facility_c.id), str(api_fixture.facility_a.id)),
        (str(api_fixture.facility_b.id), str(api_fixture.facility_c.id)),
    }
    for actor in (api_fixture.admin, api_fixture.manager):
        response_headers = headers(actor)
        for path in (
            "/api/v1/redistributions/recommendations",
            "/api/v1/transfers",
        ):
            response = client.get(path, headers=response_headers)
            assert response.status_code == 200
            body = response.json()
            assert body["pagination"]["total"] == 3
            assert len(body["data"]) == 3
            assert facility_pairs(body["data"]) == expected_pairs

        audit = client.get("/api/v1/audit", headers=response_headers)
        assert audit.status_code == 200
        audit_body = audit.json()
        assert audit_body["pagination"]["total"] == 2
        assert {item["user_id"] for item in audit_body["data"]} == {
            str(api_fixture.officer.id),
            str(api_fixture.admin.id),
        }

        unrelated_recommendation = api_fixture.recommendations["B-C"]
        unrelated_transfer = api_fixture.transfers["B-C"]
        assert (
            client.get(
                f"/api/v1/redistributions/recommendations/{unrelated_recommendation.id}",
                headers=response_headers,
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/transfers/{unrelated_transfer.id}",
                headers=response_headers,
            ).status_code
            == 200
        )
