"""Phase 18 alerts: sync rules, deduplication, acknowledgement, scope, audit, refresh."""
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import (
    Alert,
    AlertSeverity,
    AlertStatus,
    AlertType,
    AuditLog,
    Batch,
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
    PurchaseOrderStatus,
    RiskAssessment,
    RiskLevel,
    Role,
    RoleCode,
    User,
)
from app.services import alerts as alert_service
from app.services.alerts import sync_date_alerts, sync_risk_alert
from app.services.refresh import create_refresh_job, run_refresh_job


def _headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def _make_risk(
    db: Session,
    facility: Facility,
    medicine: Medicine,
    run: ForecastRun,
    *,
    level: RiskLevel,
    assessed_at: datetime | None = None,
    lead_time_days: int | None = None,
    projected_breach_date: date | None = None,
) -> RiskAssessment:
    assessment = RiskAssessment(
        facility_id=facility.id,
        medicine_id=medicine.id,
        forecast_run_id=run.id,
        assessed_at=assessed_at or datetime.now(timezone.utc),
        risk_level=level,
        currently_out_of_stock=level == RiskLevel.CRITICAL,
        days_to_breach=2,
        projected_breach_date=projected_breach_date,
        projected_stockout_date=projected_breach_date,
        projected_shortage_units=Decimal("10"),
        inventory_on_hand=Decimal("10"),
        safety_stock=Decimal("100"),
        reorder_point=Decimal("100"),
        forecast_horizon_days=14,
        calculation_version="alerts-test",
        lead_time_days=lead_time_days,
    )
    db.add(assessment)
    db.flush()
    return assessment


def _make_order(
    db: Session,
    facility: Facility,
    medicine: Medicine,
    actor: User,
    *,
    expected: date,
    status: PurchaseOrderStatus = PurchaseOrderStatus.CONFIRMED,
    reference: str | None = None,
) -> PurchaseOrder:
    order = PurchaseOrder(
        facility_id=facility.id,
        supplier_name="Synthetic Supplier",
        expected_delivery_date=expected,
        status=status,
        reference_number=reference or f"PO-{uuid4().hex[:10]}",
        order_date=expected - timedelta(days=5),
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
    db.flush()
    return order


@pytest.fixture
def env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
    today = date.today()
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
        facility_a = Facility(code="AL-A", name="Alerts Facility A", is_active=True, transfer_eligible=True)
        facility_b = Facility(code="AL-B", name="Alerts Facility B", is_active=True, transfer_eligible=True)
        medicine_a = Medicine(
            code="AL-M-A",
            generic_name="Paracetamol",
            strength="500 mg",
            dosage_form="Tablet",
            unit_of_measure="tablet",
            is_active=True,
        )
        medicine_b = Medicine(
            code="AL-M-B",
            generic_name="Amoxicillin",
            strength="250 mg",
            dosage_form="Capsule",
            unit_of_measure="capsule",
            is_active=True,
        )
        db.add_all([facility_a, facility_b, medicine_a, medicine_b])
        db.flush()

        def actor(email: str, role_code: RoleCode, facility: Facility | None) -> User:
            user = User(
                email=email,
                full_name=f"Synthetic {role_code.value}",
                password_hash=hash_password(token_urlsafe(18)),
                role=roles[role_code],
                facility_id=facility.id if facility else None,
                is_active=True,
            )
            db.add(user)
            db.flush()
            return user

        admin = actor("alerts-admin@test.example", RoleCode.ADMINISTRATOR, facility_a)
        manager = actor("alerts-manager@test.example", RoleCode.SUPPLY_CHAIN_MANAGER, facility_a)
        officer_a = actor("alerts-officer-a@test.example", RoleCode.INVENTORY_OFFICER, facility_a)
        officer_b = actor("alerts-officer-b@test.example", RoleCode.INVENTORY_OFFICER, facility_b)
        officer_none = actor("alerts-officer-none@test.example", RoleCode.INVENTORY_OFFICER, None)

        model = MLModelVersion(
            code=ForecastModelCode.MOVING_AVERAGE_7D,
            name="Moving Average 7D",
            algorithm="Moving Average",
            version="1.0",
            is_active=True,
        )
        db.add(model)
        db.flush()
        run_a = ForecastRun(
            facility_id=facility_a.id,
            medicine_id=medicine_a.id,
            model_version_id=model.id,
            forecast_start_date=today + timedelta(days=1),
            horizon_days=14,
            training_start_date=today - timedelta(days=89),
            training_end_date=today,
            data_points_used=90,
            status=ForecastRunStatus.COMPLETED,
        )
        db.add(run_a)
        db.flush()
        for offset in range(14):
            db.add(
                ForecastPoint(
                    forecast_run_id=run_a.id,
                    target_date=today + timedelta(days=1 + offset),
                    predicted_demand=Decimal("10"),
                )
            )
        db.add(
            FacilityMedicinePolicy(
                facility_id=facility_a.id,
                medicine_id=medicine_a.id,
                safety_stock=Decimal("100"),
                reorder_point=Decimal("100"),
                lead_time_days=5,
            )
        )
        db.add(
            InventoryBalance(
                facility_id=facility_a.id,
                medicine_id=medicine_a.id,
                quantity_on_hand=Decimal("10"),
            )
        )
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield {
                "engine": engine,
                "session_factory": session_factory,
                "db": db,
                "client": client,
                "today": today,
                "facility_a": facility_a,
                "facility_b": facility_b,
                "medicine_a": medicine_a,
                "medicine_b": medicine_b,
                "admin": admin,
                "manager": manager,
                "officer_a": officer_a,
                "officer_b": officer_b,
                "officer_none": officer_none,
                "model": model,
                "run_a": run_a,
            }
        app.dependency_overrides.clear()
    engine.dispose()


def _add_batch(
    env,
    *,
    facility: Facility | None = None,
    medicine: Medicine | None = None,
    number: str,
    expiry: date,
    quantity: str = "5",
) -> Batch:
    db = env["db"]
    batch = Batch(
        facility_id=(facility or env["facility_a"]).id,
        medicine_id=(medicine or env["medicine_a"]).id,
        batch_number=number,
        expiry_date=expiry,
        quantity=Decimal(quantity),
    )
    db.add(batch)
    db.commit()
    return batch


def _add_order(env, *, facility=None, medicine=None, expected, status=PurchaseOrderStatus.CONFIRMED):
    db = env["db"]
    order = _make_order(
        db,
        facility or env["facility_a"],
        medicine or env["medicine_a"],
        env["admin"],
        expected=expected,
        status=status,
    )
    db.commit()
    return order


def _alerts(db: Session, **filters) -> list[Alert]:
    query = select(Alert).order_by(Alert.created_at, Alert.id)
    for name, value in filters.items():
        query = query.where(getattr(Alert, name) == value)
    return list(db.scalars(query).all())


def test_stockout_risk_alert_triggers_reasons_and_thresholds(env):
    db = env["db"]
    today = env["today"]
    fac_a = env["facility_a"]
    fac_b = env["facility_b"]
    med_a = env["medicine_a"]
    med_b = env["medicine_b"]
    run = env["run_a"]

    # CRITICAL risk and order too late combine into one alert listing both reasons.
    _make_risk(
        db,
        fac_a,
        med_a,
        run,
        level=RiskLevel.CRITICAL,
        lead_time_days=5,
        projected_breach_date=today - timedelta(days=2),
    )
    sync_risk_alert(db, fac_a.id, med_a.id, today=today)
    db.commit()

    # HIGH risk triggers.
    _make_risk(
        db,
        fac_b,
        med_a,
        run,
        level=RiskLevel.HIGH,
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=20),
    )
    sync_risk_alert(db, fac_b.id, med_a.id, today=today)
    db.commit()

    # Order-by date within 3 days inclusive triggers on its own (MEDIUM risk).
    _make_risk(
        db,
        fac_a,
        med_b,
        run,
        level=RiskLevel.MEDIUM,
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=8),  # order by today + 3
    )
    sync_risk_alert(db, fac_a.id, med_b.id, today=today)
    db.commit()

    # Same day + 4 boundary does not trigger.
    med_c = Medicine(
        code="AL-M-C", generic_name="Ibuprofen", unit_of_measure="tablet", is_active=True
    )
    db.add(med_c)
    db.flush()
    _make_risk(
        db,
        fac_b,
        med_c,
        run,
        level=RiskLevel.MEDIUM,
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=9),  # order by today + 4
    )
    sync_risk_alert(db, fac_b.id, med_c.id, today=today)
    db.commit()

    rows = _alerts(db, alert_type=AlertType.STOCKOUT_RISK)
    by_pair = {(row.facility_id, row.medicine_id): row for row in rows}
    assert len(rows) == 3

    combined = by_pair[(fac_a.id, med_a.id)]
    assert combined.severity == AlertSeverity.CRITICAL
    assert combined.status == AlertStatus.OPEN
    assert {reason["code"] for reason in combined.reasons} == {
        "RISK_LEVEL_CRITICAL",
        "ORDER_TOO_LATE",
    }

    high_risk = by_pair[(fac_b.id, med_a.id)]
    assert high_risk.severity == AlertSeverity.HIGH
    assert [reason["code"] for reason in high_risk.reasons] == ["RISK_LEVEL_HIGH"]

    within_three = by_pair[(fac_a.id, med_b.id)]
    assert within_three.severity == AlertSeverity.MEDIUM
    assert [reason["code"] for reason in within_three.reasons] == ["ORDER_BY_WITHIN_3_DAYS"]

    assert (fac_b.id, med_c.id) not in by_pair


def test_risk_assessment_save_creates_alert_and_sync_failure_does_not_block_save(
    env, monkeypatch
):
    client = env["client"]
    db = env["db"]
    manager = _headers(env["manager"])
    payload = {
        "facility_id": str(env["facility_a"].id),
        "medicine_id": str(env["medicine_a"].id),
    }

    created = client.post("/api/v1/risk-assessments/generate", json=payload, headers=manager)
    assert created.status_code == 201, created.text
    risk_alert = db.scalar(
        select(Alert).where(
            Alert.alert_type == AlertType.STOCKOUT_RISK,
            Alert.subject_key == f"{env['facility_a'].id}:{env['medicine_a'].id}",
        )
    )
    assert risk_alert is not None
    assert risk_alert.status == AlertStatus.OPEN
    assert risk_alert.severity in {AlertSeverity.CRITICAL, AlertSeverity.HIGH}

    before_assessments = db.scalar(select(func.count()).select_from(RiskAssessment))

    def boom(*args, **kwargs):
        raise RuntimeError("alert sync exploded")

    monkeypatch.setattr(alert_service, "sync_risk_alert", boom)
    second = client.post("/api/v1/risk-assessments/generate", json=payload, headers=manager)
    assert second.status_code == 201, second.text
    db.expire_all()
    after_assessments = db.scalar(select(func.count()).select_from(RiskAssessment))
    assert after_assessments == before_assessments + 1


def test_expiry_alert_thresholds_and_positive_quantity_only(env):
    client = env["client"]
    today = env["today"]
    expired = _add_batch(env, number="EXP-OLD", expiry=today - timedelta(days=1), quantity="5")
    _add_batch(env, number="EXP-EMPTY", expiry=today - timedelta(days=1), quantity="0")
    at_today = _add_batch(env, number="EXP-TODAY", expiry=today, quantity="3")
    at_30 = _add_batch(env, number="EXP-30", expiry=today + timedelta(days=30), quantity="2")
    _add_batch(env, number="EXP-31", expiry=today + timedelta(days=31), quantity="4")

    response = client.get("/api/v1/alerts", params={"type": "EXPIRY"}, headers=_headers(env["manager"]))
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert len(rows) == 3
    by_batch = {row["batch_id"]: row for row in rows}
    assert set(by_batch) == {str(expired.id), str(at_today.id), str(at_30.id)}
    assert by_batch[str(expired.id)]["severity"] == "HIGH"
    assert [r["code"] for r in by_batch[str(expired.id)]["reasons"]] == ["BATCH_EXPIRED"]
    assert by_batch[str(at_today.id)]["severity"] == "MEDIUM"
    assert by_batch[str(at_30.id)]["severity"] == "MEDIUM"
    assert [r["code"] for r in by_batch[str(at_30.id)]["reasons"]] == ["BATCH_EXPIRING_SOON"]
    assert all(row["alert_type"] == "EXPIRY" for row in rows)
    assert all(row["facility_name"] == "Alerts Facility A" for row in rows)


def test_order_overdue_alert_thresholds_and_open_statuses(env):
    client = env["client"]
    today = env["today"]
    confirmed = _add_order(env, expected=today - timedelta(days=1))
    partial = _add_order(
        env,
        expected=today - timedelta(days=1),
        status=PurchaseOrderStatus.PARTIALLY_RECEIVED,
    )
    _add_order(env, expected=today)
    _add_order(env, expected=today - timedelta(days=1), status=PurchaseOrderStatus.RECEIVED)
    _add_order(env, expected=today - timedelta(days=1), status=PurchaseOrderStatus.CANCELLED)

    response = client.get(
        "/api/v1/alerts", params={"type": "ORDER_OVERDUE"}, headers=_headers(env["manager"])
    )
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert {row["purchase_order_id"] for row in rows} == {str(confirmed.id), str(partial.id)}
    assert all(row["severity"] == "HIGH" for row in rows)
    assert all(row["alert_type"] == "ORDER_OVERDUE" for row in rows)
    assert all(row["reasons"][0]["code"] == "ORDER_PAST_EXPECTED_DATE" for row in rows)
    assert all(row["purchase_order_reference"] == (
        confirmed.reference_number if row["purchase_order_id"] == str(confirmed.id) else partial.reference_number
    ) for row in rows)


def test_order_overdue_alert_carries_ordered_medicine_and_medicine_filter(env):
    client = env["client"]
    today = env["today"]
    order = _add_order(
        env,
        medicine=env["medicine_b"],
        expected=today - timedelta(days=1),
    )

    response = client.get(
        "/api/v1/alerts", params={"type": "ORDER_OVERDUE"}, headers=_headers(env["manager"])
    )
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert len(rows) == 1
    row = rows[0]
    assert row["purchase_order_id"] == str(order.id)
    assert row["medicine_id"] == str(env["medicine_b"].id)
    assert row["medicine_name"] == "Amoxicillin 250 mg Capsule"

    filtered = client.get(
        "/api/v1/alerts",
        params={"type": "ORDER_OVERDUE", "medicine_id": str(env["medicine_b"].id)},
        headers=_headers(env["manager"]),
    )
    assert filtered.status_code == 200, filtered.text
    assert {item["id"] for item in filtered.json()["data"]} == {row["id"]}

    other_medicine = client.get(
        "/api/v1/alerts",
        params={"type": "ORDER_OVERDUE", "medicine_id": str(env["medicine_a"].id)},
        headers=_headers(env["manager"]),
    )
    assert other_medicine.status_code == 200, other_medicine.text
    assert other_medicine.json()["data"] == []


def test_date_sync_is_idempotent_and_database_prevents_duplicate_unresolved(env):
    client = env["client"]
    today = env["today"]
    batch = _add_batch(env, number="IDEMP-1", expiry=today - timedelta(days=1), quantity="5")
    _add_order(env, expected=today - timedelta(days=1))

    first = client.get("/api/v1/alerts/open-count", headers=_headers(env["manager"]))
    second = client.get("/api/v1/alerts/open-count", headers=_headers(env["manager"]))
    listing = client.get("/api/v1/alerts", headers=_headers(env["manager"]))
    assert first.status_code == second.status_code == listing.status_code == 200
    assert first.json()["count"] == second.json()["count"] == 2
    assert listing.json()["pagination"]["total"] == 2
    db = env["db"]
    assert len(_alerts(db)) == 2

    duplicate = Alert(
        alert_type=AlertType.EXPIRY,
        severity=AlertSeverity.HIGH,
        status=AlertStatus.OPEN,
        facility_id=env["facility_a"].id,
        medicine_id=env["medicine_a"].id,
        batch_id=batch.id,
        subject_key=str(batch.id),
        reasons=[{"code": "BATCH_EXPIRED", "message": "Duplicate"}],
    )
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    assert len(_alerts(db)) == 2


def test_date_alerts_auto_resolve_and_recreate_on_recurrence(env):
    client = env["client"]
    db = env["db"]
    today = env["today"]
    batch = _add_batch(env, number="RESOLVE-1", expiry=today - timedelta(days=1), quantity="5")
    order = _add_order(env, expected=today - timedelta(days=1))

    client.get("/api/v1/alerts", headers=_headers(env["manager"]))
    first_expiry = _alerts(db, alert_type=AlertType.EXPIRY)[0]
    first_order = _alerts(db, alert_type=AlertType.ORDER_OVERDUE)[0]

    batch.quantity = Decimal("0")
    order.status = PurchaseOrderStatus.RECEIVED
    db.commit()
    resolved = client.get("/api/v1/alerts", headers=_headers(env["manager"]))
    assert resolved.status_code == 200
    db.expire_all()
    assert db.get(Alert, first_expiry.id).status == AlertStatus.RESOLVED
    assert db.get(Alert, first_expiry.id).resolved_at is not None
    assert db.get(Alert, first_order.id).status == AlertStatus.RESOLVED
    count = client.get("/api/v1/alerts/open-count", headers=_headers(env["manager"]))
    assert count.json()["count"] == 0

    db.get(Batch, batch.id).quantity = Decimal("5")
    db.commit()
    client.get("/api/v1/alerts", headers=_headers(env["manager"]))
    db.expire_all()
    unresolved = _alerts(db, alert_type=AlertType.EXPIRY, status=AlertStatus.OPEN)
    all_expiry = _alerts(db, alert_type=AlertType.EXPIRY)
    assert len(unresolved) == 1
    assert len(all_expiry) == 2
    assert unresolved[0].id != first_expiry.id


def test_acknowledge_alert_records_user_time_audit_and_is_idempotent(env):
    client = env["client"]
    db = env["db"]
    today = env["today"]
    _add_batch(env, number="ACK-1", expiry=today - timedelta(days=1), quantity="5")
    client.get("/api/v1/alerts", headers=_headers(env["manager"]))
    alert = _alerts(db)[0]

    response = client.post(
        f"/api/v1/alerts/{alert.id}/acknowledge", headers=_headers(env["officer_a"])
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ACKNOWLEDGED"
    assert body["acknowledged_by"] == str(env["officer_a"].id)
    assert body["acknowledged_by_name"] == "Synthetic INVENTORY_OFFICER"
    assert body["acknowledged_at"] is not None

    db.expire_all()
    stored = db.get(Alert, alert.id)
    assert stored.status == AlertStatus.ACKNOWLEDGED
    assert stored.acknowledged_by == env["officer_a"].id
    assert stored.acknowledged_at is not None
    audit_rows = list(
        db.scalars(
            select(AuditLog).where(
                AuditLog.entity_id == alert.id,
                AuditLog.action == "ALERT_ACKNOWLEDGED",
            )
        ).all()
    )
    assert len(audit_rows) == 1
    assert audit_rows[0].user_id == env["officer_a"].id
    assert audit_rows[0].entity_type == "alert"
    assert audit_rows[0].previous_state["status"] == "OPEN"
    assert audit_rows[0].new_state["status"] == "ACKNOWLEDGED"

    again = client.post(
        f"/api/v1/alerts/{alert.id}/acknowledge", headers=_headers(env["admin"])
    )
    assert again.status_code == 200
    db.expire_all()
    assert db.get(Alert, alert.id).acknowledged_by == env["officer_a"].id
    audit_count = db.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.entity_id == alert.id, AuditLog.action == "ALERT_ACKNOWLEDGED")
    )
    assert audit_count == 1

    # Resolved alerts cannot be acknowledged.
    db.get(Alert, alert.id).status = AlertStatus.RESOLVED
    db.commit()
    conflict = client.post(
        f"/api/v1/alerts/{alert.id}/acknowledge", headers=_headers(env["admin"])
    )
    assert conflict.status_code == 409


def test_acknowledge_all_matches_filters_audits_each_and_enforces_officer_scope(env):
    client = env["client"]
    db = env["db"]
    today = env["today"]
    _add_batch(env, number="ALL-A-HIGH", expiry=today - timedelta(days=1), quantity="5")
    _add_batch(env, number="ALL-A-MED", expiry=today + timedelta(days=5), quantity="5")
    _add_batch(
        env,
        facility=env["facility_b"],
        number="ALL-B-HIGH",
        expiry=today - timedelta(days=1),
        quantity="5",
    )
    _add_order(env, expected=today - timedelta(days=1))
    client.get("/api/v1/alerts", headers=_headers(env["manager"]))
    assert len(_alerts(db)) == 4

    forbidden = client.post(
        "/api/v1/alerts/acknowledge-all",
        params={"facility_id": str(env["facility_b"].id)},
        headers=_headers(env["officer_a"]),
    )
    assert forbidden.status_code == 403

    response = client.post(
        "/api/v1/alerts/acknowledge-all",
        params={"type": "EXPIRY", "severity": "HIGH", "status": "OPEN"},
        headers=_headers(env["manager"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["acknowledged_count"] == 2
    db.expire_all()
    acked = _alerts(db, status=AlertStatus.ACKNOWLEDGED)
    open_rows = _alerts(db, status=AlertStatus.OPEN)
    assert len(acked) == 2
    assert len(open_rows) == 2
    assert {row.alert_type for row in open_rows} == {AlertType.EXPIRY, AlertType.ORDER_OVERDUE}
    assert {row.severity for row in open_rows} == {AlertSeverity.HIGH, AlertSeverity.MEDIUM}
    audit_count = db.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "ALERT_ACKNOWLEDGED")
    )
    assert audit_count == 2

    # Officer acknowledge-all only affects own facility even without facility filter.
    for row in _alerts(db):
        row.status = AlertStatus.OPEN
    db.commit()
    officer_response = client.post(
        "/api/v1/alerts/acknowledge-all", headers=_headers(env["officer_a"])
    )
    assert officer_response.status_code == 200
    db.expire_all()
    for row in _alerts(db):
        if row.facility_id == env["facility_b"].id:
            assert row.status == AlertStatus.OPEN
        else:
            assert row.status == AlertStatus.ACKNOWLEDGED


def test_officer_scoping_for_list_open_count_and_acknowledge(env):
    client = env["client"]
    db = env["db"]
    today = env["today"]
    _add_batch(env, number="SCOPE-A", expiry=today - timedelta(days=1), quantity="5")
    batch_b = _add_batch(
        env,
        facility=env["facility_b"],
        medicine=env["medicine_b"],
        number="SCOPE-B",
        expiry=today - timedelta(days=1),
        quantity="5",
    )
    _add_order(env, facility=env["facility_b"], medicine=env["medicine_b"], expected=today - timedelta(days=1))
    client.get("/api/v1/alerts", headers=_headers(env["manager"]))

    officer = _headers(env["officer_a"])
    listing = client.get("/api/v1/alerts", headers=officer)
    assert listing.status_code == 200
    assert {row["facility_id"] for row in listing.json()["data"]} == {str(env["facility_a"].id)}
    assert listing.json()["pagination"]["total"] == 1

    other = client.get(
        "/api/v1/alerts",
        params={"facility_id": str(env["facility_b"].id)},
        headers=officer,
    )
    assert other.status_code == 403

    own_count = client.get("/api/v1/alerts/open-count", headers=officer)
    assert own_count.status_code == 200
    assert own_count.json()["count"] == 1
    other_count = client.get(
        "/api/v1/alerts/open-count",
        params={"facility_id": str(env["facility_b"].id)},
        headers=officer,
    )
    assert other_count.status_code == 403

    manager_count = client.get("/api/v1/alerts/open-count", headers=_headers(env["manager"]))
    assert manager_count.json()["count"] == 3

    other_alert = db.scalar(select(Alert).where(Alert.batch_id == batch_b.id))
    forbidden_ack = client.post(
        f"/api/v1/alerts/{other_alert.id}/acknowledge", headers=officer
    )
    assert forbidden_ack.status_code == 403

    no_facility = client.get("/api/v1/alerts", headers=_headers(env["officer_none"]))
    assert no_facility.status_code == 403


def test_open_count_counts_only_open_alerts(env):
    client = env["client"]
    db = env["db"]
    today = env["today"]
    batch = _add_batch(env, number="COUNT-1", expiry=today - timedelta(days=1), quantity="5")
    client.get("/api/v1/alerts", headers=_headers(env["manager"]))
    alert = _alerts(db)[0]
    before = client.get("/api/v1/alerts/open-count", headers=_headers(env["manager"]))
    assert before.json()["count"] == 1
    dashboard_before = client.get("/api/v1/dashboard", headers=_headers(env["manager"]))
    assert dashboard_before.json()["summary"]["open_alerts_count"] == 1
    acked = client.post(
        f"/api/v1/alerts/{alert.id}/acknowledge", headers=_headers(env["officer_a"])
    )
    assert acked.status_code == 200
    count = client.get("/api/v1/alerts/open-count", headers=_headers(env["manager"]))
    assert count.json()["count"] == 0
    dashboard_after = client.get("/api/v1/dashboard", headers=_headers(env["manager"]))
    assert dashboard_after.json()["summary"]["open_alerts_count"] == 0
    db.get(Batch, batch.id).quantity = Decimal("0")
    db.commit()
    resolved = client.get("/api/v1/alerts/open-count", headers=_headers(env["manager"]))
    assert resolved.json()["count"] == 0


def test_open_count_counts_alert_reopened_by_severity_escalation(env):
    client = env["client"]
    db = env["db"]
    today = env["today"]
    fac = env["facility_a"]
    med = env["medicine_a"]
    run = env["run_a"]
    _make_risk(
        db,
        fac,
        med,
        run,
        level=RiskLevel.HIGH,
        assessed_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=30),
    )
    sync_risk_alert(db, fac.id, med.id, today=today)
    db.commit()
    alert = _alerts(db, alert_type=AlertType.STOCKOUT_RISK)[0]
    acked = client.post(
        f"/api/v1/alerts/{alert.id}/acknowledge", headers=_headers(env["officer_a"])
    )
    assert acked.status_code == 200
    assert client.get(
        "/api/v1/alerts/open-count", headers=_headers(env["manager"])
    ).json()["count"] == 0
    assert client.get(
        "/api/v1/dashboard", headers=_headers(env["manager"])
    ).json()["summary"]["open_alerts_count"] == 0

    _make_risk(
        db,
        fac,
        med,
        run,
        level=RiskLevel.CRITICAL,
        assessed_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=30),
    )
    sync_risk_alert(db, fac.id, med.id, today=today)
    db.commit()
    db.expire_all()
    reopened = db.get(Alert, alert.id)
    assert reopened.status == AlertStatus.OPEN
    assert client.get(
        "/api/v1/alerts/open-count", headers=_headers(env["manager"])
    ).json()["count"] == 1
    assert client.get(
        "/api/v1/dashboard", headers=_headers(env["manager"])
    ).json()["summary"]["open_alerts_count"] == 1


def test_acknowledged_risk_alert_reopens_only_on_severity_rise_and_no_change_leaves_it(env):
    db = env["db"]
    today = env["today"]
    fac = env["facility_a"]
    med = env["medicine_a"]
    run = env["run_a"]
    first_time = datetime.now(timezone.utc) - timedelta(minutes=5)
    _make_risk(
        db,
        fac,
        med,
        run,
        level=RiskLevel.HIGH,
        assessed_at=first_time,
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=30),
    )
    sync_risk_alert(db, fac.id, med.id, today=today)
    db.commit()
    alert = _alerts(db, alert_type=AlertType.STOCKOUT_RISK)[0]
    alert.status = AlertStatus.ACKNOWLEDGED
    alert.acknowledged_by = env["officer_a"].id
    alert.acknowledged_at = datetime.now(timezone.utc)
    acknowledged_at = alert.acknowledged_at
    db.commit()
    alert_id = alert.id

    # Same condition does not reopen or change acknowledgement.
    sync_risk_alert(db, fac.id, med.id, today=today)
    db.commit()
    db.expire_all()
    unchanged = db.get(Alert, alert_id)
    assert unchanged.status == AlertStatus.ACKNOWLEDGED
    assert unchanged.acknowledged_by == env["officer_a"].id
    assert unchanged.acknowledged_at == acknowledged_at

    # Newer CRITICAL assessment raises severity and reopens the same alert.
    _make_risk(
        db,
        fac,
        med,
        run,
        level=RiskLevel.CRITICAL,
        assessed_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=30),
    )
    sync_risk_alert(db, fac.id, med.id, today=today)
    db.commit()
    db.expire_all()
    reopened = db.get(Alert, alert_id)
    assert reopened.status == AlertStatus.OPEN
    assert reopened.severity == AlertSeverity.CRITICAL
    assert reopened.acknowledged_by is None
    assert reopened.acknowledged_at is None
    assert {reason["code"] for reason in reopened.reasons} == {"RISK_LEVEL_CRITICAL"}
    assert len(_alerts(db, alert_type=AlertType.STOCKOUT_RISK)) == 1


def test_acknowledged_expiry_alert_reopens_when_date_turns_it_expired(env):
    db = env["db"]
    today = env["today"]
    batch = _add_batch(env, number="DATE-ESC", expiry=today + timedelta(days=10), quantity="5")
    sync_date_alerts(db, today=today)
    alert = _alerts(db, alert_type=AlertType.EXPIRY)[0]
    assert alert.severity == AlertSeverity.MEDIUM
    alert.status = AlertStatus.ACKNOWLEDGED
    alert.acknowledged_by = env["officer_a"].id
    alert.acknowledged_at = datetime.now(timezone.utc)
    db.commit()
    alert_id = alert.id

    sync_date_alerts(db, today=today + timedelta(days=15))
    db.expire_all()
    reopened = db.get(Alert, alert_id)
    assert reopened.status == AlertStatus.OPEN
    assert reopened.severity == AlertSeverity.HIGH
    assert reopened.batch_id == batch.id
    assert len(_alerts(db, alert_type=AlertType.EXPIRY)) == 1


def test_open_purchase_order_does_not_resolve_risk_alert_until_risk_assessment_decides(env):
    db = env["db"]
    today = env["today"]
    fac = env["facility_a"]
    med = env["medicine_a"]
    run = env["run_a"]
    _make_risk(
        db,
        fac,
        med,
        run,
        level=RiskLevel.HIGH,
        assessed_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        lead_time_days=5,
        projected_breach_date=today + timedelta(days=30),
    )
    sync_risk_alert(db, fac.id, med.id, today=today)
    db.commit()
    alert = _alerts(db, alert_type=AlertType.STOCKOUT_RISK)[0]

    _make_order(
        db,
        fac,
        med,
        env["admin"],
        expected=today + timedelta(days=2),
        status=PurchaseOrderStatus.CONFIRMED,
    )
    db.commit()
    sync_date_alerts(db, today=today)
    db.expire_all()
    assert db.get(Alert, alert.id).status == AlertStatus.OPEN

    _make_risk(
        db,
        fac,
        med,
        run,
        level=RiskLevel.LOW,
        assessed_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        lead_time_days=5,
        projected_breach_date=None,
    )
    sync_risk_alert(db, fac.id, med.id, today=today)
    db.commit()
    db.expire_all()
    assert db.get(Alert, alert.id).status == AlertStatus.RESOLVED


def test_refresh_all_syncs_risk_alerts(env):
    db = env["db"]
    today = env["today"]
    fac = env["facility_b"]
    med = env["medicine_b"]
    db.add(
        FacilityMedicinePolicy(
            facility_id=fac.id,
            medicine_id=med.id,
            safety_stock=Decimal("100"),
            reorder_point=Decimal("100"),
            lead_time_days=5,
        )
    )
    start = today - timedelta(days=89)
    for offset in range(90):
        db.add(
            InventoryTransaction(
                facility_id=fac.id,
                medicine_id=med.id,
                transaction_type=InventoryTransactionType.CONSUMPTION,
                quantity=Decimal("10"),
                transaction_date=start + timedelta(days=offset),
                created_by=env["admin"].id,
            )
        )
        db.add(
            InventoryTransaction(
                facility_id=env["facility_a"].id,
                medicine_id=env["medicine_a"].id,
                transaction_type=InventoryTransactionType.CONSUMPTION,
                quantity=Decimal("10"),
                transaction_date=start + timedelta(days=offset),
                created_by=env["admin"].id,
            )
        )
    db.add(
        InventoryBalance(
            facility_id=fac.id,
            medicine_id=med.id,
            quantity_on_hand=Decimal("0"),
        )
    )
    db.commit()

    job = create_refresh_job(
        db,
        started_by=env["admin"].id,
        model_code=ForecastModelCode.MOVING_AVERAGE_7D,
        horizon_days=14,
    )
    run_refresh_job(job.id, session_factory=env["session_factory"])
    db.expire_all()
    finished = db.get(type(job), job.id)
    assert finished.status.value == "completed"
    assert finished.succeeded == 2
    assert finished.failed == 0
    rows = _alerts(db, alert_type=AlertType.STOCKOUT_RISK)
    pair_alerts = [
        row
        for row in rows
        if row.subject_key == f"{fac.id}:{med.id}" and row.status == AlertStatus.OPEN
    ]
    assert len(pair_alerts) == 1
    assert pair_alerts[0].severity in {AlertSeverity.CRITICAL, AlertSeverity.HIGH}


def test_dashboard_exposes_open_alert_count_with_officer_scope_and_date_sync(env):
    client = env["client"]
    today = env["today"]
    _add_batch(env, number="DASH-A", expiry=today - timedelta(days=1), quantity="5")
    _add_order(env, expected=today - timedelta(days=1))
    _add_batch(
        env,
        facility=env["facility_b"],
        medicine=env["medicine_b"],
        number="DASH-B",
        expiry=today - timedelta(days=1),
        quantity="5",
    )

    manager_response = client.get("/api/v1/dashboard", headers=_headers(env["manager"]))
    assert manager_response.status_code == 200
    assert manager_response.json()["summary"]["open_alerts_count"] == 3

    officer_response = client.get("/api/v1/dashboard", headers=_headers(env["officer_a"]))
    assert officer_response.status_code == 200
    assert officer_response.json()["summary"]["open_alerts_count"] == 2

    forbidden = client.get(
        "/api/v1/dashboard",
        params={"facility_id": str(env["facility_b"].id)},
        headers=_headers(env["officer_a"]),
    )
    assert forbidden.status_code == 403


def test_list_filters_pagination_and_severity_then_newest_sort(env):
    client = env["client"]
    db = env["db"]
    today = env["today"]
    batch_crit = _add_batch(env, number="SORT-CRIT", expiry=today - timedelta(days=5), quantity="5")
    batch_high_old = _add_batch(env, number="SORT-H-OLD", expiry=today - timedelta(days=2), quantity="5")
    batch_high_new = _add_batch(env, number="SORT-H-NEW", expiry=today - timedelta(days=1), quantity="5")
    batch_med = _add_batch(env, number="SORT-MED", expiry=today + timedelta(days=5), quantity="5")
    _add_batch(env, number="SORT-OTHER", expiry=today - timedelta(days=1), quantity="5", facility=env["facility_b"])
    client.get("/api/v1/alerts", headers=_headers(env["manager"]))

    # Make one high alert older so newest ordering within a severity is visible.
    old_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    new_time = datetime(2026, 1, 2, tzinfo=timezone.utc)
    crit_time = datetime(2026, 1, 3, tzinfo=timezone.utc)
    row_old = db.scalar(select(Alert).where(Alert.batch_id == batch_high_old.id))
    row_new = db.scalar(select(Alert).where(Alert.batch_id == batch_high_new.id))
    row_old.created_at = old_time
    row_new.created_at = new_time
    crit_row = db.scalar(select(Alert).where(Alert.batch_id == batch_crit.id))
    crit_row.created_at = crit_time
    db.commit()

    response = client.get(
        "/api/v1/alerts",
        params={
            "type": "EXPIRY",
            "facility_id": str(env["facility_a"].id),
            "page": 1,
            "page_size": 2,
        },
        headers=_headers(env["manager"]),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["pagination"]["total"] == 4
    assert body["pagination"]["total_pages"] == 2
    first_page_ids = [row["id"] for row in body["data"]]
    assert first_page_ids == [str(crit_row.id), str(row_new.id)]

    high_only = client.get(
        "/api/v1/alerts",
        params={"severity": "HIGH", "facility_id": str(env["facility_a"].id)},
        headers=_headers(env["manager"]),
    )
    assert {row["batch_id"] for row in high_only.json()["data"]} == {
        str(batch_crit.id),
        str(batch_high_old.id),
        str(batch_high_new.id),
    }

    crit_row.status = AlertStatus.RESOLVED
    crit_row.resolved_at = datetime.now(timezone.utc)
    db.commit()
    open_only = client.get(
        "/api/v1/alerts",
        params={"status": "OPEN", "facility_id": str(env["facility_a"].id)},
        headers=_headers(env["manager"]),
    )
    assert {row["batch_id"] for row in open_only.json()["data"]} == {
        str(batch_crit.id),
        str(batch_high_old.id),
        str(batch_high_new.id),
        str(batch_med.id),
    }
    resolved_only = client.get(
        "/api/v1/alerts",
        params={"status": "RESOLVED", "facility_id": str(env["facility_a"].id)},
        headers=_headers(env["manager"]),
    )
    assert [row["batch_id"] for row in resolved_only.json()["data"]] == [str(batch_crit.id)]


def test_alerts_migration_upgrades_and_downgrades(tmp_path):
    url = f"sqlite:///{tmp_path / 'alerts_migration.sqlite'}"
    migration_env = {**os.environ, "DATABASE_URL": url, "DEBUG": "false"}
    repo = Path(__file__).resolve().parents[1]

    def alembic(*args: str) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=repo,
            env=migration_env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr

    alembic("upgrade", "head")
    engine = create_engine(url)
    inspector = inspect(engine)
    assert "alerts" in inspector.get_table_names()
    index_names = {index["name"] for index in inspector.get_indexes("alerts")}
    assert "uq_alerts_unresolved_subject" in index_names

    alembic("downgrade", "20270102_batches")
    inspector = inspect(engine)
    assert "alerts" not in inspector.get_table_names()
    alembic("upgrade", "head")
    assert "alerts" in inspect(engine).get_table_names()
    engine.dispose()
