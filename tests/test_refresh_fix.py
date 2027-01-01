from datetime import date, datetime, timedelta, timezone
from inspect import signature
from secrets import token_urlsafe
from types import SimpleNamespace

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
    AuditLog,
    ForecastModelCode,
    RefreshJob,
    RefreshJobStatus,
    Role,
    RoleCode,
    User,
)
from app.services import forecasting


def _headers(user: User) -> dict[str, str]:
    return {"Authorization": "Bearer " + create_access_token(str(user.id), user.role.code.value)}


@pytest.fixture
def env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        role = Role(code=RoleCode.ADMINISTRATOR, name="Administrator")
        admin = User(
            email="refresh-fix@test.example",
            full_name="Refresh Fix Admin",
            role=role,
            password_hash=hash_password(token_urlsafe(18)),
            is_active=True,
        )
        db.add_all([role, admin])
        db.commit()

        launched: list[str] = []
        monkeypatch.setattr(
            "app.api.routes.refresh_jobs.launch_refresh_worker",
            lambda job_id: launched.append(str(job_id)),
        )
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(db=db, client=client, admin=admin, launched=launched)
        app.dependency_overrides.clear()
    engine.dispose()


def test_latest_recovers_stale_running_job_and_allows_new_start(env):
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

    latest = env.client.get(
        "/api/v1/refresh-jobs/latest",
        headers=_headers(env.admin),
    )
    assert latest.status_code == 200
    body = latest.json()
    assert body["id"] == str(stale.id)
    assert body["status"] == "failed"
    assert body["finished_at"] is not None
    assert body["failure_reasons"]
    env.db.expire_all()
    recovered = env.db.get(RefreshJob, stale.id)
    assert recovered.status == RefreshJobStatus.FAILED
    audits = env.db.scalars(select(AuditLog).where(AuditLog.entity_id == stale.id)).all()
    assert any(log.action == "REFRESH_JOB_FINISHED" for log in audits)

    started = env.client.post(
        "/api/v1/refresh-jobs",
        json={},
        headers=_headers(env.admin),
    )
    assert started.status_code == 202
    assert started.json()["status"] == "running"
    assert len(env.launched) == 1


def test_latest_leaves_fresh_running_job_unchanged(env):
    now = datetime.now(timezone.utc)
    fresh = RefreshJob(
        status=RefreshJobStatus.RUNNING,
        model=ForecastModelCode.MOVING_AVERAGE_7D.value,
        horizon=30,
        total=5,
        succeeded=2,
        failed=0,
        failure_reasons=[],
        started_by=env.admin.id,
        started_at=now,
        updated_at=now,
    )
    env.db.add(fresh)
    env.db.commit()

    latest = env.client.get(
        "/api/v1/refresh-jobs/latest",
        headers=_headers(env.admin),
    )
    assert latest.status_code == 200
    body = latest.json()
    assert body["id"] == str(fresh.id)
    assert body["status"] == "running"
    assert body["finished_at"] is None
    assert body["failure_reasons"] == []
    env.db.expire_all()
    unchanged = env.db.get(RefreshJob, fresh.id)
    assert unchanged.status == RefreshJobStatus.RUNNING
    assert unchanged.finished_at is None
    assert unchanged.failure_reasons == []


def test_operational_random_forest_defaults_to_single_job_and_keeps_values():
    assert signature(forecasting._random_forest_predict).parameters["n_jobs"].default == 1
    assert signature(forecasting._forecast_result).parameters["n_jobs"].default == 1

    values = [float(5 + (index % 7)) for index in range(90)]
    start_date = date(2026, 1, 1)
    parallel = forecasting._forecast_result(
        values,
        ForecastModelCode.RANDOM_FOREST,
        14,
        start_date,
        n_jobs=-1,
    )
    single = forecasting._forecast_result(
        values,
        ForecastModelCode.RANDOM_FOREST,
        14,
        start_date,
        n_jobs=1,
    )
    default = forecasting._forecast_result(
        values,
        ForecastModelCode.RANDOM_FOREST,
        14,
        start_date,
    )
    assert single.predictions == parallel.predictions
    assert default.predictions == parallel.predictions
    assert single.mae == parallel.mae
    assert default.mae == parallel.mae
