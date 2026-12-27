from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.core import ForecastPoint, ForecastRun, RiskAssessment, RiskLevel
from app.services.redistribution import generate_recommendation
from app.services.risk import generate_risk_assessment
from tests.redistribution_support import HORIZON
from tests.redistribution_support import env as _env  # noqa: F401


def _rewrite_forecast(
    env,
    facility,
    days_ago: int,
    *,
    past_quantity: Decimal = Decimal("1"),
    rest_quantity: Decimal = Decimal("1"),
    point_count: int = HORIZON,
) -> None:
    run = env.db.scalar(
        select(ForecastRun).where(
            ForecastRun.facility_id == facility.id,
            ForecastRun.medicine_id == env.medicine.id,
        )
    )
    assert run is not None
    today = date.today()
    start = today - timedelta(days=days_ago - 1)
    run.forecast_start_date = start
    points = list(
        env.db.scalars(
            select(ForecastPoint)
            .where(ForecastPoint.forecast_run_id == run.id)
            .order_by(ForecastPoint.target_date)
        ).all()
    )
    assert len(points) == HORIZON
    for offset, point in enumerate(points):
        point.target_date = date(1990, 1, 1) + timedelta(days=offset)
    env.db.flush()
    for offset, point in enumerate(points):
        if offset >= point_count:
            env.db.delete(point)
            continue
        point.target_date = start + timedelta(days=offset)
        point.predicted_demand = (
            past_quantity if point.target_date < today else rest_quantity
        )
    env.db.commit()


def test_risk_rejects_forecast_generated_four_days_ago(env):
    _rewrite_forecast(env, env.donor, 4)
    with pytest.raises(HTTPException) as error:
        generate_risk_assessment(env.db, env.donor.id, env.medicine.id)
    assert error.value.status_code == 422
    assert "stale" in error.value.detail.lower()
    assert env.db.scalars(select(RiskAssessment)).all() == []


def test_risk_ignores_past_points_of_three_day_old_forecast(env):
    _rewrite_forecast(
        env,
        env.donor,
        3,
        past_quantity=Decimal("1000"),
        rest_quantity=Decimal("1"),
    )
    assessment = generate_risk_assessment(env.db, env.donor.id, env.medicine.id)
    assert assessment.risk_level == RiskLevel.LOW


def test_donor_forecast_generated_four_days_ago_is_not_a_feasible_donor(env):
    _rewrite_forecast(env, env.donor, 4)
    with pytest.raises(HTTPException) as error:
        generate_recommendation(
            env.db,
            env.destination.id,
            env.medicine.id,
            HORIZON,
            env.actor.id,
        )
    assert error.value.status_code == 422
    assert "NO_FEASIBLE_DONOR" in error.value.detail


def test_destination_forecast_generated_four_days_ago_is_stale(env):
    _rewrite_forecast(env, env.destination, 4)
    with pytest.raises(HTTPException) as error:
        generate_recommendation(
            env.db,
            env.destination.id,
            env.medicine.id,
            HORIZON,
            env.actor.id,
        )
    assert error.value.status_code == 422
    assert "stale" in error.value.detail.lower()


def test_three_day_old_forecasts_use_only_current_and_future_points(env):
    _rewrite_forecast(
        env,
        env.donor,
        3,
        past_quantity=Decimal("1000"),
        rest_quantity=Decimal("1"),
    )
    _rewrite_forecast(
        env,
        env.destination,
        3,
        past_quantity=Decimal("1000"),
        rest_quantity=Decimal("1"),
    )
    recommendation = generate_recommendation(
        env.db,
        env.destination.id,
        env.medicine.id,
        HORIZON,
        env.actor.id,
    )
    assert recommendation.recommended_quantity == Decimal("22.00")


def test_forecast_generated_today_with_seven_points_is_rejected(env):
    _rewrite_forecast(env, env.destination, 0, point_count=7)
    with pytest.raises(HTTPException) as error:
        generate_recommendation(
            env.db,
            env.destination.id,
            env.medicine.id,
            HORIZON,
            env.actor.id,
        )
    assert error.value.status_code == 422
    assert "only 7 daily points" in error.value.detail
