from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.services.experiments import position_result
from app.services.redistribution import _get_position, generate_recommendation
from tests.redistribution_support import HORIZON
from tests.redistribution_support import env_factory as _env_factory  # noqa: F401


def test_late_delivery_gives_donor_no_surplus_and_no_feasible_donor(env_factory):
    env = env_factory(
        donor_stock=Decimal("100"),
        donor_safety=Decimal("20"),
        donor_demand=Decimal("20"),
        donor_incoming=((14, Decimal("300")),),
    )
    position = _get_position(env.db, env.donor.id, env.medicine.id, HORIZON, None)
    assert position.available_surplus == Decimal("0.00")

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


def test_late_delivery_reduces_surplus_to_lowest_projected_stock(env_factory):
    env = env_factory(
        donor_stock=Decimal("100"),
        donor_safety=Decimal("10"),
        donor_demand=Decimal("5"),
        donor_incoming=((14, Decimal("50")),),
    )
    position = _get_position(env.db, env.donor.id, env.medicine.id, HORIZON, None)
    assert position.available_surplus == Decimal("25.00")


def test_late_delivery_increases_shortage_to_lowest_projected_stock(env_factory):
    env = env_factory(
        destination_stock=Decimal("30"),
        destination_safety=Decimal("10"),
        destination_demand=Decimal("5"),
        destination_incoming=((14, Decimal("200")),),
    )
    position = _get_position(env.db, env.destination.id, env.medicine.id, HORIZON, None)
    assert position.calculated_shortage == Decimal("45.00")


def test_early_delivery_keeps_lowest_projected_surplus(env_factory):
    env = env_factory(
        donor_stock=Decimal("100"),
        donor_safety=Decimal("10"),
        donor_demand=Decimal("5"),
        donor_incoming=((1, Decimal("50")),),
    )
    position = _get_position(env.db, env.donor.id, env.medicine.id, HORIZON, None)
    assert position.available_surplus == Decimal("70.00")


def test_early_delivery_cannot_count_current_stock_below_safety_as_surplus(env_factory):
    env = env_factory(
        donor_stock=Decimal("20"),
        donor_safety=Decimal("10"),
        donor_demand=Decimal("1"),
        donor_incoming=((1, Decimal("100")),),
    )
    position = _get_position(env.db, env.donor.id, env.medicine.id, HORIZON, None)
    assert position.available_surplus == Decimal("10.00")


def test_scenario_position_uses_lowest_projected_stock_for_available_surplus():
    today = date.today()
    snapshot = {
        "stock": "100",
        "safety": "20",
        "points": [
            [(today + timedelta(days=offset)).isoformat(), "20"]
            for offset in range(HORIZON)
        ],
        "incoming": [[(today + timedelta(days=13)).isoformat(), "300"]],
    }
    result = position_result(snapshot, today)
    assert result["available_surplus"] == Decimal("0.00")
