from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.core import (
    Batch,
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
    Role,
    RoleCode,
    User,
)
from app.services.redistribution import (
    CALCULATION_VERSION,
    PLAN_CALCULATION_VERSION,
    PLAN_DONOR_MARGIN_DAYS,
    generate_donor_plan,
    generate_recommendation,
)

HORIZON = 14
TODAY = date.today()


def _add_forecast(
    db: Session,
    model: MLModelVersion,
    facility: Facility,
    medicine: Medicine,
    daily_demand: Decimal,
) -> None:
    start = TODAY
    run = ForecastRun(
        facility_id=facility.id,
        medicine_id=medicine.id,
        model_version_id=model.id,
        forecast_start_date=start,
        horizon_days=HORIZON,
        training_start_date=start - timedelta(days=30),
        training_end_date=start - timedelta(days=1),
        data_points_used=30,
        status=ForecastRunStatus.COMPLETED,
    )
    db.add(run)
    db.flush()
    db.add_all(
        ForecastPoint(
            forecast_run_id=run.id,
            target_date=start + timedelta(days=offset),
            predicted_demand=Decimal(daily_demand),
        )
        for offset in range(HORIZON)
    )


def _add_batch(
    db: Session,
    facility: Facility,
    medicine: Medicine,
    number: str,
    expiry_offset_days: int,
    quantity: str | Decimal,
) -> Batch:
    batch = Batch(
        facility_id=facility.id,
        medicine_id=medicine.id,
        batch_number=number,
        expiry_date=TODAY + timedelta(days=expiry_offset_days),
        quantity=Decimal(quantity),
    )
    db.add(batch)
    return batch


def _build_network(
    db: Session,
    *,
    donors: list[dict],
    destination_shortage: str | Decimal = Decimal("10"),
    destination_lat: float | None = 0.0,
    destination_lon: float | None = 0.0,
    with_users: bool = False,
) -> SimpleNamespace:
    medicine = Medicine(code="PARA", generic_name="Paracetamol", unit_of_measure="unit")
    model = MLModelVersion(
        code=ForecastModelCode.MOVING_AVERAGE_7D,
        name="Moving Average",
        algorithm="Moving Average",
        version="1.0",
    )
    destination_id = UUID(int=900)
    destination = Facility(
        id=destination_id,
        code="DEST",
        name="Destination",
        latitude=destination_lat,
        longitude=destination_lon,
        transfer_eligible=True,
        is_active=True,
    )
    db.add_all([medicine, model, destination])
    db.flush()

    users = {}
    if with_users:
        roles = {}
        for code in RoleCode:
            role = Role(code=code, name=code.value)
            db.add(role)
            roles[code] = role
        db.flush()
        for code in RoleCode:
            email = f"{code.value.lower()}@donor-plan.example"
            user = User(
                email=email,
                full_name=code.value,
                role=roles[code],
                password_hash=hash_password("test-only-password"),
                is_active=True,
            )
            db.add(user)
            users[code] = user

    shortage = Decimal(destination_shortage)
    destination_demand = Decimal("1")
    destination_safety = max(Decimal("10"), shortage)
    destination_stock = destination_safety + destination_demand * HORIZON - shortage
    db.add(
        FacilityMedicinePolicy(
            facility_id=destination.id,
            medicine_id=medicine.id,
            safety_stock=destination_safety,
            reorder_point=Decimal("0"),
            lead_time_days=0,
        )
    )
    db.add(
        InventoryBalance(
            facility_id=destination.id,
            medicine_id=medicine.id,
            quantity_on_hand=destination_stock,
        )
    )
    _add_forecast(db, model, destination, medicine, destination_demand)

    facilities: dict[str, Facility] = {"destination": destination}
    for index, spec in enumerate(donors, start=1):
        facility_id = spec.get("id") or UUID(int=index)
        facility = Facility(
            id=facility_id,
            code=spec["code"],
            name=spec.get("name", spec["code"]),
            latitude=spec.get("lat"),
            longitude=spec.get("lon"),
            transfer_eligible=spec.get("transfer_eligible", True),
            is_active=spec.get("is_active", True),
        )
        db.add(facility)
        db.flush()
        facilities[spec["code"]] = facility
        surplus = Decimal(spec.get("surplus", "0"))
        demand = Decimal(spec.get("demand", "0"))
        safety = Decimal(spec.get("safety", "10"))
        batch_specs = spec.get("batches", [])
        expired_quantity = sum(
            Decimal(quantity)
            for offset, quantity in batch_specs
            if offset < 0
        )
        for batch_index, (offset, quantity) in enumerate(batch_specs, start=1):
            _add_batch(
                db,
                facility,
                medicine,
                f"{spec['code']}-B{batch_index}",
                offset,
                quantity,
            )
        stock = safety + demand * HORIZON + surplus + expired_quantity
        db.add(
            FacilityMedicinePolicy(
                facility_id=facility.id,
                medicine_id=medicine.id,
                safety_stock=safety,
                reorder_point=Decimal("0"),
                lead_time_days=0,
            )
        )
        db.add(
            InventoryBalance(
                facility_id=facility.id,
                medicine_id=medicine.id,
                quantity_on_hand=stock,
            )
        )
        _add_forecast(db, model, facility, medicine, demand)

    db.commit()
    return SimpleNamespace(
        db=db,
        medicine=medicine,
        destination=destination,
        facilities=facilities,
        users=users,
        actor=users.get(RoleCode.SUPPLY_CHAIN_MANAGER),
        shortage=shortage,
    )


@pytest.fixture
def plan_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _plan(env: SimpleNamespace, actor_id: UUID | None = None):
    return generate_donor_plan(
        env.db,
        env.destination.id,
        env.medicine.id,
        HORIZON,
        actor_id or uuid4(),
    )


def test_plan_prefers_unexpired_batch_expiring_within_90_days(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("5"),
        donors=[
            {"code": "NEAR", "lat": 0.001, "lon": 0.0, "surplus": "10"},
            {
                "code": "EXPIRING",
                "lat": 1.0,
                "lon": 0.0,
                "surplus": "10",
                "batches": [(20, "10")],
            },
        ],
    )

    result = _plan(env)

    assert len(result.recommendations) == 1
    recommendation = result.recommendations[0]
    assert recommendation.source_facility_id == env.facilities["EXPIRING"].id
    assert recommendation.recommended_quantity == Decimal("5.00")
    constraints = recommendation.constraint_results
    assert constraints["rank"] == 1
    assert "expiring" in constraints["reason"].lower()
    assert constraints["expiry_date_used"] == (TODAY + timedelta(days=20)).isoformat()
    assert constraints["distance_km"] is not None
    assert constraints["calculation_version"] == PLAN_CALCULATION_VERSION
    assert result.uncovered_shortage == Decimal("0.00")


def test_plan_orders_earliest_expiry_before_distance(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("9"),
        donors=[
            {
                "code": "EXP-LATE",
                "lat": 0.001,
                "lon": 0.0,
                "surplus": "3",
                "batches": [(50, "3")],
            },
            {
                "code": "EXP-SOON-FAR",
                "lat": 1.0,
                "lon": 0.0,
                "surplus": "3",
                "batches": [(10, "3")],
            },
            {
                "code": "EXP-SOON-NEAR",
                "lat": 0.001,
                "lon": 0.0,
                "surplus": "3",
                "batches": [(10, "3")],
            },
            {"code": "NEAR-NO-BATCH", "lat": 0.0005, "lon": 0.0, "surplus": "3"},
        ],
    )

    result = _plan(env)

    assert [rec.source_facility_id for rec in result.recommendations] == [
        env.facilities["EXP-SOON-NEAR"].id,
        env.facilities["EXP-SOON-FAR"].id,
        env.facilities["EXP-LATE"].id,
    ]
    assert [rec.constraint_results["rank"] for rec in result.recommendations] == [1, 2, 3]
    assert result.uncovered_shortage == Decimal("0.00")


def test_plan_ignores_expired_and_beyond_90_day_batches_for_priority(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("5"),
        donors=[
            {"code": "NEAR", "lat": 0.001, "lon": 0.0, "surplus": "10"},
            {
                "code": "EXPIRED",
                "lat": 1.0,
                "lon": 0.0,
                "surplus": "10",
                "batches": [(-1, "5")],
            },
            {
                "code": "TOO-LATE",
                "lat": 1.0,
                "lon": 0.0,
                "surplus": "10",
                "batches": [(100, "5")],
            },
        ],
    )

    result = _plan(env)

    assert len(result.recommendations) == 1
    assert result.recommendations[0].source_facility_id == env.facilities["NEAR"].id
    assert result.recommendations[0].constraint_results["expiry_date_used"] is None
    assert "nearest" in result.recommendations[0].constraint_results["reason"].lower()


def test_plan_includes_batch_expiring_on_day_90(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("5"),
        donors=[
            {"code": "NEAR", "lat": 0.001, "lon": 0.0, "surplus": "10"},
            {
                "code": "DAY-90",
                "lat": 1.0,
                "lon": 0.0,
                "surplus": "10",
                "batches": [(90, "5")],
            },
        ],
    )

    result = _plan(env)

    assert result.recommendations[0].source_facility_id == env.facilities["DAY-90"].id
    assert result.recommendations[0].constraint_results["expiry_date_used"] == (
        TODAY + timedelta(days=90)
    ).isoformat()


def test_plan_orders_missing_coordinates_last_and_distance_before_surplus(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("10"),
        destination_lat=0.0,
        destination_lon=0.0,
        donors=[
            {"code": "MISSING", "lat": None, "lon": None, "surplus": "100"},
            {"code": "FAR", "lat": 1.0, "lon": 0.0, "surplus": "3"},
            {"code": "NEAR", "lat": 0.01, "lon": 0.0, "surplus": "3"},
        ],
    )

    result = _plan(env)

    assert [rec.source_facility_id for rec in result.recommendations] == [
        env.facilities["NEAR"].id,
        env.facilities["FAR"].id,
        env.facilities["MISSING"].id,
    ]
    assert [rec.recommended_quantity for rec in result.recommendations] == [
        Decimal("3.00"),
        Decimal("3.00"),
        Decimal("4.00"),
    ]
    missing = result.recommendations[2]
    assert missing.constraint_results["distance_km"] is None
    assert "coordinates" in missing.constraint_results["reason"].lower()
    assert result.uncovered_shortage == Decimal("0.00")


def test_plan_orders_equal_distance_by_larger_surplus_then_facility_id(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("12"),
        destination_lat=0.0,
        destination_lon=0.0,
        donors=[
            {"id": UUID(int=10), "code": "A", "lat": 0.0, "lon": 0.0, "surplus": "5"},
            {"id": UUID(int=20), "code": "B", "lat": 0.0, "lon": 0.0, "surplus": "3"},
            {"id": UUID(int=30), "code": "C", "lat": 0.0, "lon": 0.0, "surplus": "5"},
        ],
    )

    result = _plan(env)

    assert [rec.source_facility_id for rec in result.recommendations] == [
        env.facilities["A"].id,
        env.facilities["C"].id,
        env.facilities["B"].id,
    ]
    assert [rec.recommended_quantity for rec in result.recommendations] == [
        Decimal("5.00"),
        Decimal("5.00"),
        Decimal("2.00"),
    ]
    assert all(rec.constraint_results["distance_km"] == 0.0 for rec in result.recommendations)


def test_plan_records_haversine_distance_in_km(plan_db):
    from math import asin, cos, radians, sin, sqrt

    def expected_distance(lat1, lon1, lat2, lon2):
        radius = 6371.0088
        dlat = radians(lat2 - lat1)
        dlon = radians(lon2 - lon1)
        a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
        return 2 * radius * asin(sqrt(a))

    env = _build_network(
        plan_db,
        destination_shortage=Decimal("5"),
        destination_lat=-1.3,
        destination_lon=36.8,
        donors=[
            {"code": "NEAR", "lat": -1.301, "lon": 36.801, "surplus": "10"},
        ],
    )

    result = _plan(env)
    distance = result.recommendations[0].constraint_results["distance_km"]
    assert distance == pytest.approx(
        expected_distance(-1.3, 36.8, -1.301, 36.801),
        rel=1e-3,
    )


def test_plan_limits_to_three_donors_and_records_uncovered_shortage(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("20"),
        donors=[
            {"code": f"D{index}", "lat": 0.0, "lon": 0.0, "surplus": "4"}
            for index in range(1, 5)
        ],
    )

    result = _plan(env)

    assert len(result.recommendations) == 3
    assert [rec.recommended_quantity for rec in result.recommendations] == [
        Decimal("4.00"),
        Decimal("4.00"),
        Decimal("4.00"),
    ]
    assert result.destination_shortage_units == Decimal("20.00")
    assert result.covered_quantity == Decimal("12.00")
    assert result.uncovered_shortage == Decimal("8.00")
    for rank, rec in enumerate(result.recommendations, start=1):
        assert rec.status.value == "PENDING_REVIEW"
        assert rec.constraint_results["rank"] == rank
        assert rec.constraint_results["uncovered_shortage"] == 8.0
        assert rec.constraint_results["shortage_left_uncovered"] == 8.0
        assert rec.constraint_results["calculation_version"] == PLAN_CALCULATION_VERSION
        assert rec.constraint_results["recommendation_feasible"] is True


def test_plan_partial_cover_with_fewer_donors_records_remaining_shortage(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("10"),
        donors=[
            {"code": "D1", "lat": 0.0, "lon": 0.0, "surplus": "4"},
            {"code": "D2", "lat": 0.0, "lon": 0.0, "surplus": "3"},
        ],
    )

    result = _plan(env)

    assert len(result.recommendations) == 2
    assert result.covered_quantity == Decimal("7.00")
    assert result.uncovered_shortage == Decimal("3.00")
    assert all(rec.constraint_results["uncovered_shortage"] == 3.0 for rec in result.recommendations)


def test_plan_skips_quantities_below_one_unit(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("6"),
        donors=[
            {"code": "TINY", "lat": 0.0, "lon": 0.0, "surplus": "0.50"},
            {"code": "LARGE", "lat": 0.1, "lon": 0.0, "surplus": "5"},
            {"code": "REST", "lat": 0.2, "lon": 0.0, "surplus": "5"},
        ],
    )

    result = _plan(env)

    assert [rec.source_facility_id for rec in result.recommendations] == [
        env.facilities["LARGE"].id,
        env.facilities["REST"].id,
    ]
    assert [rec.recommended_quantity for rec in result.recommendations] == [
        Decimal("5.00"),
        Decimal("1.00"),
    ]
    assert result.uncovered_shortage == Decimal("0.00")


def test_plan_stops_when_remaining_shortage_is_below_one_unit(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("5.50"),
        donors=[
            {"code": "FIRST", "lat": 0.0, "lon": 0.0, "surplus": "5"},
            {"code": "SECOND", "lat": 0.1, "lon": 0.0, "surplus": "5"},
        ],
    )

    result = _plan(env)

    assert len(result.recommendations) == 1
    assert result.recommendations[0].source_facility_id == env.facilities["FIRST"].id
    assert result.recommendations[0].recommended_quantity == Decimal("5.00")
    assert result.uncovered_shortage == Decimal("0.50")


def test_plan_rolls_back_all_recommendations_on_failure(plan_db, monkeypatch):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("10"),
        donors=[
            {"code": "D1", "lat": 0.0, "lon": 0.0, "surplus": "4"},
            {"code": "D2", "lat": 0.1, "lon": 0.0, "surplus": "4"},
            {"code": "D3", "lat": 0.2, "lon": 0.0, "surplus": "4"},
        ],
    )
    calls = {"count": 0}
    original = __import__(
        "app.services.redistribution", fromlist=["_build_plan_recommendation"]
    )._build_plan_recommendation

    def flaky(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("synthetic failure while creating second recommendation")
        return original(*args, **kwargs)

    monkeypatch.setattr("app.services.redistribution._build_plan_recommendation", flaky)

    with pytest.raises(RuntimeError, match="synthetic failure"):
        _plan(env)

    plan_db.expire_all()
    assert plan_db.scalar(select(func.count()).select_from(RedistributionRecommendation)) == 0


def test_existing_generate_behavior_is_unchanged_and_plan_version_is_bumped(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("10"),
        with_users=True,
        donors=[
            {
                "code": "LARGEST-FAR",
                "lat": 1.0,
                "lon": 0.0,
                "surplus": "20",
            },
            {
                "code": "EXPIRING-NEAR",
                "lat": 0.001,
                "lon": 0.0,
                "surplus": "5",
                "batches": [(10, "5")],
            },
        ],
    )

    old = generate_recommendation(
        env.db,
        env.destination.id,
        env.medicine.id,
        HORIZON,
        env.actor.id,
    )
    assert old.source_facility_id == env.facilities["LARGEST-FAR"].id
    assert old.recommended_quantity == Decimal("10.00")
    assert old.constraint_results["calculation_version"] == CALCULATION_VERSION
    assert old.constraint_results["calculation_version"] == "redistribution-1.2"
    assert "rank" not in old.constraint_results

    # Release the old pending recommendation's destination commitment so the plan can run.
    old.status = old.status.__class__.REJECTED
    env.db.commit()

    plan = _plan(env, actor_id=env.actor.id)
    assert len(plan.recommendations) == 2
    assert [rec.source_facility_id for rec in plan.recommendations] == [
        env.facilities["EXPIRING-NEAR"].id,
        env.facilities["LARGEST-FAR"].id,
    ]
    assert all(
        rec.constraint_results["calculation_version"] == PLAN_CALCULATION_VERSION
        for rec in plan.recommendations
    )
    assert PLAN_CALCULATION_VERSION != CALCULATION_VERSION


def test_plan_applies_three_day_donor_margin_and_records_it(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("10"),
        donors=[
            {
                "code": "MARGIN",
                "lat": 0.0,
                "lon": 0.0,
                "surplus": "10",
                "demand": "2",
            },
        ],
    )

    result = _plan(env)

    assert PLAN_DONOR_MARGIN_DAYS == 3
    recommendation = result.recommendations[0]
    assert recommendation.recommended_quantity == Decimal("4.00")
    assert recommendation.source_surplus_units == Decimal("4.00")
    assert result.uncovered_shortage == Decimal("6.00")
    constraints = recommendation.constraint_results
    assert constraints["donor_margin_days"] == 3
    assert constraints["donor_margin_units"] == pytest.approx(6.0)
    assert constraints["plan_surplus_units"] == pytest.approx(4.0)


def test_plan_margin_never_below_zero_and_skips_zero_plan_surplus(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("5"),
        donors=[
            {
                "code": "WIPED",
                "lat": 0.0,
                "lon": 0.0,
                "surplus": "5",
                "demand": "2",
            },
            {
                "code": "USABLE",
                "lat": 0.1,
                "lon": 0.0,
                "surplus": "5",
                "demand": "1",
            },
        ],
    )

    result = _plan(env)

    assert [rec.source_facility_id for rec in result.recommendations] == [
        env.facilities["USABLE"].id,
    ]
    assert result.recommendations[0].recommended_quantity == Decimal("2.00")
    assert result.recommendations[0].constraint_results["plan_surplus_units"] == pytest.approx(
        2.0
    )
    assert result.uncovered_shortage == Decimal("3.00")


def test_plan_orders_by_plan_surplus_after_margin(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("5"),
        donors=[
            {
                "code": "HIGH-CURRENT",
                "lat": 0.0,
                "lon": 0.0,
                "surplus": "10",
                "demand": "2",
            },
            {
                "code": "HIGH-PLAN",
                "lat": 0.0,
                "lon": 0.0,
                "surplus": "5",
                "demand": "0",
            },
        ],
    )

    result = _plan(env)

    assert len(result.recommendations) == 1
    assert result.recommendations[0].source_facility_id == env.facilities["HIGH-PLAN"].id
    assert result.recommendations[0].recommended_quantity == Decimal("5.00")


def test_single_donor_generation_does_not_apply_plan_margin(plan_db):
    env = _build_network(
        plan_db,
        destination_shortage=Decimal("10"),
        with_users=True,
        donors=[
            {
                "code": "DONOR",
                "lat": 0.0,
                "lon": 0.0,
                "surplus": "10",
                "demand": "2",
            },
        ],
    )

    old = generate_recommendation(
        env.db,
        env.destination.id,
        env.medicine.id,
        HORIZON,
        env.actor.id,
    )

    assert old.recommended_quantity == Decimal("10.00")
    assert "donor_margin_days" not in old.constraint_results
    assert "donor_margin_units" not in old.constraint_results


@pytest.fixture
def api_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        env = _build_network(
            db,
            destination_shortage=Decimal("10"),
            with_users=True,
            donors=[
                {"code": "D1", "lat": 0.0, "lon": 0.0, "surplus": "4"},
                {"code": "D2", "lat": 0.1, "lon": 0.0, "surplus": "4"},
                {"code": "D3", "lat": 0.2, "lon": 0.0, "surplus": "4"},
            ],
        )
        headers = {
            code: {"Authorization": "Bearer " + create_access_token(str(user.id), code.value)}
            for code, user in env.users.items()
        }
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(client=client, db=db, env=env, headers=headers)
        app.dependency_overrides.clear()
    engine.dispose()


def test_generate_plan_endpoint_permissions_and_response(api_env):
    client = api_env.client
    payload = {
        "destination_facility_id": str(api_env.env.destination.id),
        "medicine_id": str(api_env.env.medicine.id),
        "planning_horizon_days": HORIZON,
    }

    anonymous = client.post("/api/v1/redistributions/recommendations/generate-plan", json=payload)
    assert anonymous.status_code == 401

    officer = client.post(
        "/api/v1/redistributions/recommendations/generate-plan",
        json=payload,
        headers=api_env.headers[RoleCode.INVENTORY_OFFICER],
    )
    assert officer.status_code == 403

    response = client.post(
        "/api/v1/redistributions/recommendations/generate-plan",
        json=payload,
        headers=api_env.headers[RoleCode.SUPPLY_CHAIN_MANAGER],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["destination_facility_id"] == str(api_env.env.destination.id)
    assert body["medicine_id"] == str(api_env.env.medicine.id)
    assert body["planning_horizon_days"] == HORIZON
    assert Decimal(body["destination_shortage_units"]) == Decimal("10")
    assert Decimal(body["covered_quantity"]) == Decimal("10")
    assert Decimal(body["uncovered_shortage"]) == Decimal("0")
    assert Decimal(body["shortage_left_uncovered"]) == Decimal("0")
    recommendations = body["recommendations"]
    assert len(recommendations) == 3
    assert [Decimal(item["recommended_quantity"]) for item in recommendations] == [
        Decimal("4"),
        Decimal("4"),
        Decimal("2"),
    ]
    for rank, item in enumerate(recommendations, start=1):
        constraints = item["constraint_results"]
        assert constraints["rank"] == rank
        assert constraints["reason"]
        assert "distance_km" in constraints
        assert "expiry_date_used" in constraints
        assert constraints["uncovered_shortage"] == 0.0
        assert constraints["shortage_left_uncovered"] == 0.0
        assert constraints["calculation_version"] == PLAN_CALCULATION_VERSION


def test_generate_plan_endpoint_allows_administrator(api_env):
    response = api_env.client.post(
        "/api/v1/redistributions/recommendations/generate-plan",
        json={
            "destination_facility_id": str(api_env.env.destination.id),
            "medicine_id": str(api_env.env.medicine.id),
            "planning_horizon_days": HORIZON,
        },
        headers=api_env.headers[RoleCode.ADMINISTRATOR],
    )
    assert response.status_code == 201, response.text


def test_existing_generate_endpoint_response_is_unchanged(api_env):
    response = api_env.client.post(
        "/api/v1/redistributions/recommendations/generate",
        json={
            "destination_facility_id": str(api_env.env.destination.id),
            "medicine_id": str(api_env.env.medicine.id),
            "planning_horizon_days": HORIZON,
        },
        headers=api_env.headers[RoleCode.ADMINISTRATOR],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["constraint_results"]["calculation_version"] == CALCULATION_VERSION
    assert "rank" not in body["constraint_results"]
    assert Decimal(body["recommended_quantity"]) == Decimal("4")
