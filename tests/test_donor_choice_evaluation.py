from __future__ import annotations

from datetime import date, timedelta
from math import asin, cos, radians, sin, sqrt
from uuid import UUID

import pytest

from app.services.backtest import BacktestResult, BacktestRow
from app.services.evaluation_report import (
    donor_choice_comparison,
    redistribution_coverage,
)

TODAY = date(2026, 12, 30)
D = TODAY - timedelta(days=7)


def uid(value: int) -> UUID:
    return UUID(int=value)


def make_row(
    *,
    method: str = "rop",
    facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    as_of_date: date = D,
    stock: float = 100.0,
    safety_stock: float = 20.0,
    predicted_demand: float = 0.0,
    actual_demand: float = 0.0,
    predicted_shortage: float = 0.0,
    actual_shortage: float = 0.0,
) -> BacktestRow:
    facility = facility_id or uid(1)
    medicine = medicine_id or uid(100)
    return BacktestRow(
        facility_id=facility,
        facility_code=f"F-{facility.int}",
        medicine_id=medicine,
        medicine_code=f"M-{medicine.int}",
        as_of_date=as_of_date,
        method=method,
        lead_time_days=5,
        stock=stock,
        safety_stock=safety_stock,
        already_below=False,
        warned=False,
        actual_breach=False,
        predicted_days_to_breach=None,
        actual_days_to_breach=None,
        predicted_shortage=predicted_shortage,
        actual_shortage=actual_shortage,
        predicted_demand=predicted_demand,
        actual_demand=actual_demand,
    )


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = (
        sin(dlat / 2) ** 2
        + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    )
    return 2 * radius * asin(sqrt(a))


def test_donor_choice_comparison_compares_largest_single_with_nearest_up_to_three():
    medicine = uid(10)
    far, near_a, near_b, near_c, near_d, destination = (
        uid(1),
        uid(2),
        uid(3),
        uid(4),
        uid(5),
        uid(6),
    )
    rows = [
        # Largest single donor: surplus 50, unsafe after actual demand.
        make_row(
            facility_id=far,
            medicine_id=medicine,
            stock=70,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=55,
        ),
        # Four near donors with surplus 5 each; only three may be used.
        make_row(
            facility_id=near_a,
            medicine_id=medicine,
            stock=25,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=near_b,
            medicine_id=medicine,
            stock=25,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=near_c,
            medicine_id=medicine,
            stock=25,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=near_d,
            medicine_id=medicine,
            stock=25,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=destination,
            medicine_id=medicine,
            stock=10,
            safety_stock=10,
            predicted_demand=30,
            actual_demand=20,
            predicted_shortage=20,
            actual_shortage=20,
        ),
    ]
    coordinates = {
        far: (1.0, 0.0),
        near_a: (0.01, 0.0),
        near_b: (0.02, 0.0),
        near_c: (0.03, 0.0),
        near_d: (0.04, 0.0),
        destination: (0.0, 0.0),
    }
    eligible = {far, near_a, near_b, near_c, near_d}

    comparison = donor_choice_comparison(rows, "rop", eligible, coordinates)

    largest = comparison["largest_single"]
    assert largest.covered_actual_shortage == pytest.approx(20.0)
    assert largest.actual_shortage == pytest.approx(20.0)
    assert largest.coverage == pytest.approx(1.0)
    assert largest.donor_transfers == 1
    assert largest.unsafe_donor_transfers == 1
    assert largest.unsafe_donor_rate == pytest.approx(1.0)
    assert largest.mean_distance_km == pytest.approx(haversine(0, 0, 1, 0))
    assert largest.distance_transfers == 1

    nearest = comparison["nearest_up_to_3"]
    expected_near_distances = [
        haversine(0, 0, 0.01, 0),
        haversine(0, 0, 0.02, 0),
        haversine(0, 0, 0.03, 0),
    ]
    assert nearest.covered_actual_shortage == pytest.approx(15.0)
    assert nearest.actual_shortage == pytest.approx(20.0)
    assert nearest.coverage == pytest.approx(0.75)
    assert nearest.donor_transfers == 3
    assert nearest.unsafe_donor_transfers == 0
    assert nearest.unsafe_donor_rate == pytest.approx(0.0)
    assert nearest.mean_distance_km == pytest.approx(
        sum(expected_near_distances) / len(expected_near_distances)
    )
    assert nearest.distance_transfers == 3

    baseline = redistribution_coverage(rows, "rop", eligible)
    assert largest.covered_actual_shortage == pytest.approx(
        baseline.covered_actual_shortage
    )
    assert largest.coverage == pytest.approx(baseline.coverage)
    assert largest.donor_transfers == baseline.donor_transfers
    assert largest.unsafe_donor_transfers == baseline.unsafe_donor_transfers
    assert largest.unsafe_donor_rate == pytest.approx(baseline.unsafe_donor_rate)


def test_nearest_up_to_three_puts_missing_coordinates_last_and_excludes_them_from_mean_distance():
    medicine = uid(10)
    missing, near, farther, destination = uid(1), uid(2), uid(3), uid(4)
    rows = [
        make_row(
            facility_id=missing,
            medicine_id=medicine,
            stock=110,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=near,
            medicine_id=medicine,
            stock=24,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=farther,
            medicine_id=medicine,
            stock=24,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=destination,
            medicine_id=medicine,
            stock=10,
            safety_stock=10,
            predicted_demand=22,
            actual_demand=12,
            predicted_shortage=12,
            actual_shortage=12,
        ),
    ]
    coordinates = {
        missing: None,
        near: (0.01, 0.0),
        farther: (0.02, 0.0),
        destination: (0.0, 0.0),
    }

    metrics = donor_choice_comparison(
        rows, "rop", {missing, near, farther}, coordinates
    )["nearest_up_to_3"]

    # near gives 4, farther gives 4, then missing-coordinate donor gives the last 4.
    assert metrics.covered_actual_shortage == pytest.approx(12.0)
    assert metrics.coverage == pytest.approx(1.0)
    assert metrics.donor_transfers == 3
    assert metrics.distance_transfers == 2
    expected_mean = (
        haversine(0, 0, 0.01, 0) + haversine(0, 0, 0.02, 0)
    ) / 2
    assert metrics.mean_distance_km == pytest.approx(expected_mean)


def test_nearest_plan_coverage_counts_destination_actual_shortage_once():
    medicine = uid(10)
    donor_a, donor_b, destination = uid(1), uid(2), uid(3)
    rows = [
        make_row(
            facility_id=donor_a,
            medicine_id=medicine,
            stock=24,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=donor_b,
            medicine_id=medicine,
            stock=24,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=destination,
            medicine_id=medicine,
            stock=10,
            safety_stock=10,
            predicted_demand=20,
            actual_demand=10,
            predicted_shortage=10,
            actual_shortage=3,
        ),
    ]
    coordinates = {
        donor_a: (0.01, 0.0),
        donor_b: (0.02, 0.0),
        destination: (0.0, 0.0),
    }

    metrics = donor_choice_comparison(
        rows, "rop", {donor_a, donor_b}, coordinates
    )["nearest_up_to_3"]

    # Both donors transfer 4 units (8 total), but actual shortage is only 3.
    assert metrics.donor_transfers == 2
    assert metrics.covered_actual_shortage == pytest.approx(3.0)
    assert metrics.actual_shortage == pytest.approx(3.0)
    assert metrics.coverage == pytest.approx(1.0)


def test_plan_with_margin_reserves_three_days_of_donor_forecast_demand():
    medicine = uid(10)
    donor, destination = uid(1), uid(2)
    rows = [
        # Surplus 10, forecast demand 10 over 5 days => average daily 2;
        # three-day margin is 6, leaving plan surplus 4.
        make_row(
            facility_id=donor,
            medicine_id=medicine,
            stock=30,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=destination,
            medicine_id=medicine,
            stock=10,
            safety_stock=10,
            predicted_demand=20,
            actual_demand=10,
            predicted_shortage=10,
            actual_shortage=10,
        ),
    ]
    coordinates = {donor: (0.01, 0.0), destination: (0.0, 0.0)}

    comparison = donor_choice_comparison(
        rows, "rop", {donor}, coordinates
    )

    assert comparison["nearest_up_to_3"].covered_actual_shortage == pytest.approx(10.0)
    with_margin = comparison["nearest_up_to_3_with_margin"]
    assert with_margin.covered_actual_shortage == pytest.approx(4.0)
    assert with_margin.coverage == pytest.approx(0.4)


def test_donor_choice_ties_order_by_surplus_then_facility_id_and_skip_sub_unit():
    medicine = uid(10)
    donor_a, donor_b, tiny, destination = uid(10), uid(20), uid(30), uid(40)
    rows = [
        make_row(
            facility_id=donor_a,
            medicine_id=medicine,
            stock=25,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=donor_b,
            medicine_id=medicine,
            stock=23,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
        ),
        make_row(
            facility_id=tiny,
            medicine_id=medicine,
            stock=10.5,
            safety_stock=10,
            predicted_demand=0,
            actual_demand=0,
        ),
        make_row(
            facility_id=destination,
            medicine_id=medicine,
            stock=10,
            safety_stock=10,
            predicted_demand=20,
            actual_demand=10,
            predicted_shortage=10,
            actual_shortage=10,
        ),
    ]
    coordinates = {
        donor_a: (0.01, 0.0),
        donor_b: (0.01, 0.0),
        tiny: (0.0, 0.0),
        destination: (0.0, 0.0),
    }

    metrics = donor_choice_comparison(
        rows, "rop", {donor_a, donor_b, tiny}, coordinates
    )["nearest_up_to_3"]

    # tiny's 0.5 surplus is below one unit and is skipped. donor_a has larger
    # surplus than donor_b at equal distance, so donor_a transfers 5 and donor_b 3.
    assert metrics.donor_transfers == 2
    assert metrics.covered_actual_shortage == pytest.approx(8.0)
    assert metrics.coverage == pytest.approx(0.8)


def test_build_donor_choice_cli_writes_separate_report_for_rop_ma7_step_7(
    monkeypatch, tmp_path
):
    from scripts import build_donor_choice as build_cli

    class DummySession:
        def __enter__(self):
            return object()

        def __exit__(self, *args):
            return False

    as_of = date(2026, 12, 30)
    backtest_calls = []
    medicine = uid(10)
    donor, destination = uid(1), uid(2)

    def fake_run_backtest(db, **kwargs):
        backtest_calls.append(kwargs)
        methods = tuple(kwargs["methods"])
        rows = [
            make_row(
                method=method,
                facility_id=donor,
                medicine_id=medicine,
                as_of_date=kwargs["today"],
                stock=30,
                safety_stock=10,
                predicted_demand=10,
                actual_demand=0,
            )
            for method in methods
        ] + [
            make_row(
                method=method,
                facility_id=destination,
                medicine_id=medicine,
                as_of_date=kwargs["today"],
                stock=10,
                safety_stock=10,
                predicted_demand=20,
                actual_demand=10,
                predicted_shortage=10,
                actual_shortage=10,
            )
            for method in methods
        ]
        return BacktestResult(
            rows=rows,
            skipped_windows=0,
            skipped_censored_windows=0,
            skipped_insufficient_history=0,
            series_count=2,
            as_of_dates=(kwargs["today"],),
            methods=methods,
        )

    monkeypatch.setattr(build_cli, "SessionLocal", lambda: DummySession())
    monkeypatch.setattr(
        build_cli,
        "load_evaluation_context",
        lambda db: (
            {donor},
            {donor: (0.01, 0.0), destination: (0.0, 0.0)},
            date(2024, 12, 31),
            as_of,
        ),
    )
    monkeypatch.setattr(build_cli, "run_backtest", fake_run_backtest)

    output = tmp_path / "donor-choice.md"
    assert (
        build_cli.main(
            [
                "--out",
                str(output),
                "--as-of",
                as_of.isoformat(),
                "--days",
                "180",
                "--step",
                "7",
                "--methods",
                "rop",
                "ma7",
                "--workers",
                "1",
            ]
        )
        == 0
    )
    assert len(backtest_calls) == 1
    call = backtest_calls[0]
    assert tuple(call["methods"]) == ("rop", "ma7")
    assert call["step"] == 7
    assert call["days"] == 180
    assert call["today"] == as_of
    assert not (tmp_path / "results.md").exists()

    markdown = output.read_text(encoding="utf-8")
    assert "largest single donor" in markdown.lower()
    assert "nearest, up to 3 donors" in markdown.lower()
    assert "expiry" in markdown.lower()
    assert "not simulated" in markdown.lower()
    assert "Mean distance" in markdown
    assert "ROP" in markdown and "MA7" in markdown
    assert "2026-12-30" in markdown
