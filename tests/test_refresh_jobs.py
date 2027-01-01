from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from secrets import token_urlsafe
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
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
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    MLModelVersion,
    RefreshJob,
    RefreshJobStatus,
    RiskAssessment,
    Role,
    RoleCode,
    SystemSetting,
    User,
)
from app.services import refresh as refresh_service
from app.services.system_settings import SETTINGS_ID


def headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


def add_history(db: Session, facility_id, medicine_id, actor_id, end_date: date, days: int = 90):
    start = end_date - timedelta(days=days - 1)
    for offset in range(days):
        db.add(
            InventoryTransaction(
                facility_id=facility_id,
                medicine_id=medicine_id,
                transaction_type=InventoryTransactionType.CONSUMPTION,
                quantity=Decimal("10"),
                transaction_date=start + timedelta(days=offset),
                created_by=actor_id,
            )
        )
    db.commit()


def add_policy(db: Session, facility_id, medicine_id):
    db.add(
        FacilityMedicinePolicy(
            facility_id=facility_id,
            medicine_id=medicine_id,
            safety_stock=Decimal("20"),
            reorder_point=Decimal("40"),
            lead_time_days=5,
        )
    )
    db.commit()


@pytest.fixture
def env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False, class_=Session
    )
    with Session(engine) as db:
        roles = {
            code: Role(code=code, name=code.value)
            for code in (RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER, RoleCode.INVENTORY_OFFICER)
        }
        db.add_all(roles.values())
        db.flush()
        users = {}
        for code, role in roles.items():
            users[code] = User(
                email=f"{code.value.lower()}@refresh.test",
                full_name=code.value.title(),
                role=role,
                password_hash=hash_password(token_urlsafe(18)),
                is_active=True,
            )
        db.add_all(users.values())

        facilities = {
            "active_a": Facility(code="RF-A", name="Active A", is_active=True),
            "active_b": Facility(code="RF-B", name="Active B", is_active=True),
            "inactive": Facility(code="RF-I", name="Inactive", is_active=False),
        }
        medicines = {
            "active_1": Medicine(code="RF-M1", generic_name="Medicine One", unit_of_measure="unit", is_active=True),
            "active_2": Medicine(code="RF-M2", generic_name="Medicine Two", unit_of_measure="unit", is_active=True),
            "inactive": Medicine(code="RF-MI", generic_name="Inactive Medicine", unit_of_measure="unit", is_active=False),
        }
        models = [
            MLModelVersion(
                code=ForecastModelCode.MOVING_AVERAGE_7D,
                name="Moving Average 7D",
                algorithm="Moving Average",
                version="1.0",
                is_active=True,
            ),
            MLModelVersion(
                code=ForecastModelCode.RANDOM_FOREST,
                name="Random Forest",
                algorithm="Random Forest",
                version="1.0",
                is_active=True,
            ),
        ]
        db.add_all([*facilities.values(), *medicines.values(), *models])
        db.commit()

        launched: list[str] = []
        monkeypatch.setattr(
            "app.api.routes.refresh_jobs.launch_refresh_worker",
            lambda job_id: launched.append(str(job_id)),
        )
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(
                engine=engine,
                db=db,
                client=client,
                session_factory=session_factory,
                launched=launched,
                facilities=facilities,
                medicines=medicines,
                admin=users[RoleCode.ADMINISTRATOR],
                manager=users[RoleCode.SUPPLY_CHAIN_MANAGER],
                officer=users[RoleCode.INVENTORY_OFFICER],
            )
        app.dependency_overrides.clear()
    engine.dispose()


@pytest.mark.parametrize(
    "role", [RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER]
)
def test_admin_and_manager_can_start_and_read_latest_refresh_job(env, role):
    user = env.admin if role == RoleCode.ADMINISTRATOR else env.manager
    started = env.client.post("/api/v1/refresh-jobs", json={}, headers=headers(user))
    assert started.status_code == 202
    body = started.json()
    assert body["status"] == "running"
    assert len(env.launched) == 1

    latest = env.client.get("/api/v1/refresh-jobs/latest", headers=headers(user))
    assert latest.status_code == 200
    assert latest.json()["id"] == body["id"]


def test_inventory_officer_and_anonymous_cannot_use_refresh_endpoints(env):
    started = env.client.post(
        "/api/v1/refresh-jobs", json={}, headers=headers(env.officer)
    )
    assert started.status_code == 403
    latest = env.client.get("/api/v1/refresh-jobs/latest", headers=headers(env.officer))
    assert latest.status_code == 403

    assert env.client.post("/api/v1/refresh-jobs", json={}).status_code == 401
    assert env.client.get("/api/v1/refresh-jobs/latest").status_code == 401


def test_start_defaults_model_and_uses_settings_horizon(env):
    env.db.add(
        SystemSetting(
            id=SETTINGS_ID,
            forecast_default_horizon_days=14,
            reporting_default_days=30,
        )
    )
    env.db.commit()

    response = env.client.post(
        "/api/v1/refresh-jobs", json={}, headers=headers(env.admin)
    )
    assert response.status_code == 202
    body = response.json()
    assert body["model"] == "MOVING_AVERAGE_7D"
    assert body["horizon"] == 14
    assert body["total"] == 0
    assert body["failure_reasons"] == []

    job = env.db.get(RefreshJob, UUID(body["id"]))
    job.status = RefreshJobStatus.COMPLETED
    env.db.commit()

    explicit = env.client.post(
        "/api/v1/refresh-jobs",
        json={"model_code": "RANDOM_FOREST", "horizon_days": 7},
        headers=headers(env.manager),
    )
    assert explicit.status_code == 202
    assert explicit.json()["model"] == "RANDOM_FOREST"
    assert explicit.json()["horizon"] == 7


def test_second_start_returns_409_until_running_job_finishes(env):
    first = env.client.post(
        "/api/v1/refresh-jobs", json={}, headers=headers(env.admin)
    )
    assert first.status_code == 202

    second = env.client.post(
        "/api/v1/refresh-jobs", json={}, headers=headers(env.manager)
    )
    assert second.status_code == 409
    assert "already running" in second.json()["detail"].lower()

    refresh_service.run_refresh_job(
        first.json()["id"], session_factory=env.session_factory
    )
    env.db.expire_all()
    assert env.db.get(RefreshJob, UUID(first.json()["id"])).status == RefreshJobStatus.COMPLETED

    third = env.client.post(
        "/api/v1/refresh-jobs", json={}, headers=headers(env.admin)
    )
    assert third.status_code == 202


def test_worker_refreshes_eligible_pairs_and_records_each_failure(env):
    today = date.today()
    for facility_key, medicine_key, end_date in (
        ("active_a", "active_1", today - timedelta(days=1)),
        ("active_b", "active_1", today - timedelta(days=1)),
        ("active_a", "active_2", today - timedelta(days=30)),
    ):
        add_policy(
            env.db,
            env.facilities[facility_key].id,
            env.medicines[medicine_key].id,
        )
    add_history(
        env.db,
        env.facilities["active_a"].id,
        env.medicines["active_1"].id,
        env.admin.id,
        today - timedelta(days=1),
    )
    add_history(
        env.db,
        env.facilities["active_b"].id,
        env.medicines["active_1"].id,
        env.admin.id,
        today - timedelta(days=1),
    )
    add_history(
        env.db,
        env.facilities["active_a"].id,
        env.medicines["active_2"].id,
        env.admin.id,
        today - timedelta(days=30),
    )
    add_policy(
        env.db,
        env.facilities["inactive"].id,
        env.medicines["active_1"].id,
    )
    add_policy(
        env.db,
        env.facilities["active_a"].id,
        env.medicines["inactive"].id,
    )

    job = refresh_service.create_refresh_job(env.db, started_by=env.admin.id)
    assert job.total == 3

    refresh_service.run_refresh_job(job.id, session_factory=env.session_factory)
    env.db.expire_all()
    finished = env.db.get(RefreshJob, job.id)
    assert finished.status == RefreshJobStatus.COMPLETED
    assert finished.total == 3
    assert finished.succeeded == 2
    assert finished.failed == 1
    assert finished.finished_at is not None
    assert len(finished.failure_reasons) == 1
    failure = finished.failure_reasons[0]
    assert failure["facility_id"] == str(env.facilities["active_a"].id)
    assert failure["medicine_id"] == str(env.medicines["active_2"].id)
    assert "out of date" in failure["reason"].lower()

    assert env.db.scalar(select(func.count()).select_from(ForecastRun)) == 2
    assert env.db.scalar(select(func.count()).select_from(RiskAssessment)) == 2
    assert env.db.scalar(select(func.count()).select_from(ForecastPoint)) == 60


def test_missing_history_pair_is_recorded_and_run_continues(env, monkeypatch):
    today = date.today()
    add_policy(env.db, env.facilities["active_a"].id, env.medicines["active_1"].id)
    add_policy(env.db, env.facilities["active_b"].id, env.medicines["active_1"].id)
    add_history(
        env.db,
        env.facilities["active_a"].id,
        env.medicines["active_1"].id,
        env.admin.id,
        today - timedelta(days=1),
    )
    job = refresh_service.create_refresh_job(env.db, started_by=env.admin.id)
    assert job.total == 2

    refresh_service.run_refresh_job(job.id, session_factory=env.session_factory)
    env.db.expire_all()
    finished = env.db.get(RefreshJob, job.id)
    assert finished.status == RefreshJobStatus.COMPLETED
    assert finished.succeeded == 1
    assert finished.failed == 1
    assert "Insufficient consumption history" in finished.failure_reasons[0]["reason"]


def test_failed_pair_rolls_back_partial_forecast_and_risk(env, monkeypatch):
    today = date.today()
    add_policy(env.db, env.facilities["active_a"].id, env.medicines["active_1"].id)
    add_history(
        env.db,
        env.facilities["active_a"].id,
        env.medicines["active_1"].id,
        env.admin.id,
        today - timedelta(days=1),
    )
    job = refresh_service.create_refresh_job(env.db, started_by=env.admin.id)

    def failing_risk(*args, **kwargs):
        raise HTTPException(status_code=422, detail="Synthetic risk failure")

    monkeypatch.setattr(refresh_service, "generate_risk_assessment", failing_risk)
    refresh_service.run_refresh_job(job.id, session_factory=env.session_factory)
    env.db.expire_all()
    finished = env.db.get(RefreshJob, job.id)
    assert finished.status == RefreshJobStatus.COMPLETED
    assert finished.succeeded == 0
    assert finished.failed == 1
    assert finished.failure_reasons[0]["reason"] == "Synthetic risk failure"
    assert env.db.scalar(select(func.count()).select_from(ForecastRun)) == 0
    assert env.db.scalar(select(func.count()).select_from(ForecastPoint)) == 0
    assert env.db.scalar(select(func.count()).select_from(RiskAssessment)) == 0


def test_stale_running_job_is_marked_failed_before_new_start(env):
    old_time = datetime.now(timezone.utc) - timedelta(minutes=11)
    stale = RefreshJob(
        status=RefreshJobStatus.RUNNING,
        model=ForecastModelCode.MOVING_AVERAGE_7D.value,
        horizon=30,
        total=5,
        succeeded=2,
        failed=0,
        failure_reasons=[],
        started_by=env.admin.id,
        started_at=old_time,
        updated_at=old_time,
    )
    env.db.add(stale)
    env.db.commit()

    response = env.client.post(
        "/api/v1/refresh-jobs", json={}, headers=headers(env.manager)
    )
    assert response.status_code == 202
    env.db.expire_all()
    recovered = env.db.get(RefreshJob, stale.id)
    assert recovered.status == RefreshJobStatus.FAILED
    assert recovered.finished_at is not None
    assert recovered.failure_reasons
    audits = env.db.scalars(select(AuditLog).where(AuditLog.entity_id == stale.id)).all()
    assert any(
        log.action == "REFRESH_JOB_FINISHED" and log.user_id == env.admin.id
        for log in audits
    )


def test_worker_stops_when_its_job_is_no_longer_running(env):
    today = date.today()
    add_policy(env.db, env.facilities["active_a"].id, env.medicines["active_1"].id)
    add_history(
        env.db,
        env.facilities["active_a"].id,
        env.medicines["active_1"].id,
        env.admin.id,
        today - timedelta(days=1),
    )
    job = refresh_service.create_refresh_job(env.db, started_by=env.admin.id)
    job.status = RefreshJobStatus.FAILED
    job.finished_at = datetime.now(timezone.utc)
    job.failure_reasons = [{"reason": "Stopped by test"}]
    env.db.commit()

    refresh_service.run_refresh_job(job.id, session_factory=env.session_factory)
    env.db.expire_all()
    assert env.db.scalar(select(func.count()).select_from(ForecastRun)) == 0
    assert env.db.scalar(select(func.count()).select_from(RiskAssessment)) == 0
    assert env.db.get(RefreshJob, job.id).status == RefreshJobStatus.FAILED


def test_worker_writes_start_and_finish_audit_entries(env):
    today = date.today()
    add_policy(env.db, env.facilities["active_a"].id, env.medicines["active_1"].id)
    add_history(
        env.db,
        env.facilities["active_a"].id,
        env.medicines["active_1"].id,
        env.admin.id,
        today - timedelta(days=1),
    )
    job = refresh_service.create_refresh_job(env.db, started_by=env.admin.id)
    refresh_service.run_refresh_job(job.id, session_factory=env.session_factory)
    env.db.expire_all()
    logs = env.db.scalars(
        select(AuditLog).where(AuditLog.entity_id == job.id).order_by(AuditLog.timestamp)
    ).all()
    assert [log.action for log in logs] == ["REFRESH_JOB_STARTED", "REFRESH_JOB_FINISHED"]
    assert all(log.entity_type == "refresh_job" for log in logs)
    assert all(log.user_id == env.admin.id for log in logs)
    assert logs[-1].new_state["status"] == "completed"
    assert logs[-1].new_state["succeeded"] == 1
    assert logs[-1].new_state["failed"] == 0
