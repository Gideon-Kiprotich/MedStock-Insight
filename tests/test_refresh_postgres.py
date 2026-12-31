"""Concurrent refresh starts against a disposable PostgreSQL schema."""
import os
from concurrent.futures import ThreadPoolExecutor
from secrets import token_urlsafe
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import RefreshJob, Role, RoleCode, User


@pytest.fixture
def pg_refresh():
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
        user = User(
            email="refresh-pg@test.example",
            full_name="Refresh PG Admin",
            password_hash=hash_password(token_urlsafe(24)),
            role=role,
            is_active=True,
        )
        db.add_all([role, user])
        db.commit()
        token = create_access_token(str(user.id), role.code.value)
    try:
        yield engine, token
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def test_two_concurrent_start_requests_only_create_one_running_job(pg_refresh, monkeypatch):
    engine, token = pg_refresh
    from app.api.routes import refresh_jobs as refresh_routes

    real_create = refresh_routes.create_refresh_job
    barrier = Barrier(2)

    def synchronized_create(*args, **kwargs):
        barrier.wait(timeout=10)
        return real_create(*args, **kwargs)

    monkeypatch.setattr(refresh_routes, "create_refresh_job", synchronized_create)
    monkeypatch.setattr(refresh_routes, "launch_refresh_worker", lambda job_id: None)

    def override_get_db():
        db = Session(engine)
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        def send_start(_):
            with TestClient(app) as client:
                response = client.post(
                    "/api/v1/refresh-jobs",
                    json={},
                    headers={"Authorization": f"Bearer {token}"},
                )
                return response.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(pool.map(send_start, range(2)))
    finally:
        app.dependency_overrides.clear()

    assert statuses == [202, 409]
    with Session(engine) as db:
        running = db.scalar(
            select(func.count())
            .select_from(RefreshJob)
            .where(RefreshJob.status == "running")
        )
        total = db.scalar(select(func.count()).select_from(RefreshJob))
        assert running == 1
        assert total == 1
