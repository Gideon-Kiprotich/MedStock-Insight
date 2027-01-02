"""Real PostgreSQL concurrency check for donor-plan generation."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import RedistributionRecommendation
from app.services.redistribution import generate_donor_plan
from tests.test_donor_plan import HORIZON, _build_network


@pytest.fixture
def pg_plan():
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
        env = _build_network(
            db,
            destination_shortage=Decimal("10"),
            with_users=True,
            donors=[
                {"code": "DONOR", "lat": 0.0, "lon": 0.0, "surplus": "10"},
            ],
        )
        yield engine, env.destination.id, env.medicine.id, env.actor.id
    engine.dispose()
    with admin.begin() as connection:
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin.dispose()


def test_concurrent_plans_do_not_promise_the_same_surplus_twice(pg_plan):
    engine, destination_id, medicine_id, actor_id = pg_plan
    barrier = Barrier(2)

    def worker(_):
        with Session(engine) as db:
            barrier.wait(timeout=10)
            try:
                plan = generate_donor_plan(
                    db,
                    destination_id,
                    medicine_id,
                    HORIZON,
                    actor_id,
                )
                return ("created", sum(rec.recommended_quantity for rec in plan.recommendations))
            except HTTPException as exc:
                db.rollback()
                return (str(exc.status_code), Decimal("0"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, range(2)))

    assert sorted(status for status, _ in results) == ["422", "created"]
    total_promised = sum(quantity for _, quantity in results)
    assert total_promised == Decimal("10.00")
    with Session(engine) as db:
        recommendations = db.scalars(
            select(RedistributionRecommendation).where(
                RedistributionRecommendation.destination_facility_id == destination_id
            )
        ).all()
        assert len(recommendations) == 1
        assert sum(rec.recommended_quantity for rec in recommendations) == Decimal("10.00")
        assert db.scalar(
            select(func.count()).select_from(RedistributionRecommendation)
        ) == 1
