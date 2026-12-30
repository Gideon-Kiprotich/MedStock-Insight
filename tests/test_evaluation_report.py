from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
)
from app.services.backtest import BacktestRow, run_backtest
from app.services.evaluation_report import (
    bootstrap_intervals,
    confusion_metrics,
    days_to_breach_mae,
    forecast_error_metrics,
    format_metric,
    redistribution_coverage,
    shortage_error,
    warning_days_metrics,
)

TODAY = date(2026, 6, 1)
D = TODAY - timedelta(days=7)


def uid(value: int) -> UUID:
    return UUID(int=value)


def make_row(
    *,
    method: str = "rop",
    facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    as_of_date: date = D,
    lead_time_days: int = 5,
    stock: float = 100.0,
    safety_stock: float = 20.0,
    already_below: bool = False,
    warned: bool = False,
    actual_breach: bool = False,
    predicted_days_to_breach: int | None = None,
    actual_days_to_breach: int | None = None,
    predicted_shortage: float = 0.0,
    actual_shortage: float = 0.0,
    predicted_demand: float = 0.0,
    actual_demand: float = 0.0,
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
        lead_time_days=lead_time_days,
        stock=stock,
        safety_stock=safety_stock,
        already_below=already_below,
        warned=warned,
        actual_breach=actual_breach,
        predicted_days_to_breach=predicted_days_to_breach,
        actual_days_to_breach=actual_days_to_breach,
        predicted_shortage=predicted_shortage,
        actual_shortage=actual_shortage,
        predicted_demand=predicted_demand,
        actual_demand=actual_demand,
    )


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_backtest_rows_include_lead_time_demand_totals_without_changing_predictions(db):
    facility = Facility(code="EV-F", name="Evaluation Facility", is_active=True)
    medicine = Medicine(code="EV-M", generic_name="Paracetamol", unit_of_measure="unit")
    db.add_all([facility, medicine])
    db.flush()
    history_start = D - timedelta(days=90)
    db.add(
        InventoryTransaction(
            facility_id=facility.id,
            medicine_id=medicine.id,
            transaction_type=InventoryTransactionType.RECEIPT,
            quantity=Decimal("970"),
            transaction_date=history_start,
            created_by=facility.id,
        )
    )
    for offset in range(90):
        db.add(
            InventoryTransaction(
                facility_id=facility.id,
                medicine_id=medicine.id,
                transaction_type=InventoryTransactionType.CONSUMPTION,
                quantity=Decimal("10"),
                transaction_date=history_start + timedelta(days=offset),
                created_by=facility.id,
            )
        )
    for offset in range(5):
        db.add(
            InventoryTransaction(
                facility_id=facility.id,
                medicine_id=medicine.id,
                transaction_type=InventoryTransactionType.CONSUMPTION,
                quantity=Decimal("8"),
                transaction_date=D + timedelta(days=offset),
                created_by=facility.id,
            )
        )
    db.add(
        FacilityMedicinePolicy(
            facility_id=facility.id,
            medicine_id=medicine.id,
            safety_stock=Decimal("30"),
            reorder_point=Decimal("1"),
            lead_time_days=5,
        )
    )
    db.add(
        InventoryBalance(
            facility_id=facility.id,
            medicine_id=medicine.id,
            quantity_on_hand=Decimal("30"),
        )
    )
    db.flush()

    result = run_backtest(
        db,
        days=7,
        step=7,
        methods=("rop", "ma7"),
        today=TODAY,
    )
    assert len(result.rows) == 2
    by_method = {row.method: row for row in result.rows}
    for method in ("rop", "ma7"):
        row = by_method[method]
        assert row.predicted_days_to_breach == 4
        assert row.predicted_shortage == pytest.approx(10.0)
        assert row.actual_breach is True
        assert row.actual_days_to_breach == 5
        assert row.predicted_demand == pytest.approx(50.0)
        assert row.actual_demand == pytest.approx(40.0)


def test_confusion_metrics_exclude_already_below_and_handle_zero_denominators():
    rows = [
        make_row(warned=True, actual_breach=True),
        make_row(warned=True, actual_breach=False),
        make_row(warned=False, actual_breach=True),
        make_row(warned=False, actual_breach=False),
        make_row(already_below=True, warned=True, actual_breach=True),
        make_row(method="ma7", warned=True, actual_breach=True),
    ]
    metrics = confusion_metrics(rows, "rop")
    assert (metrics.tp, metrics.fp, metrics.fn, metrics.tn) == (1, 1, 1, 1)
    assert metrics.precision == pytest.approx(0.5)
    assert metrics.recall == pytest.approx(0.5)
    assert metrics.f1 == pytest.approx(0.5)

    zero = confusion_metrics(
        [make_row(warned=False, actual_breach=False), make_row(already_below=True, warned=True, actual_breach=True)],
        "rop",
    )
    assert (zero.tp, zero.fp, zero.fn, zero.tn) == (0, 0, 0, 1)
    assert zero.precision is None
    assert zero.recall is None
    assert zero.f1 is None
    assert format_metric(zero.precision) == "n/a"

    both_zero = confusion_metrics(
        [
            make_row(warned=True, actual_breach=False),
            make_row(warned=False, actual_breach=True),
        ],
        "rop",
    )
    assert both_zero.precision == 0.0
    assert both_zero.recall == 0.0
    assert both_zero.f1 is None
    assert format_metric(both_zero.f1) == "n/a"


def test_days_to_breach_mae_and_shortage_error_hand_calculated():
    rows = [
        make_row(
            warned=True,
            actual_breach=True,
            predicted_days_to_breach=3,
            actual_days_to_breach=5,
            predicted_shortage=10,
            actual_shortage=4,
        ),
        make_row(
            warned=True,
            actual_breach=True,
            predicted_days_to_breach=4,
            actual_days_to_breach=3,
            predicted_shortage=2,
            actual_shortage=6,
        ),
        make_row(
            warned=True,
            actual_breach=False,
            predicted_days_to_breach=1,
            predicted_shortage=99,
            actual_shortage=7,
        ),
        make_row(
            already_below=True,
            warned=True,
            actual_breach=True,
            predicted_days_to_breach=0,
            actual_days_to_breach=0,
            predicted_shortage=8,
            actual_shortage=0,
        ),
    ]
    assert days_to_breach_mae(rows, "rop") == pytest.approx(1.5)
    # Absolute shortage errors: 6 + 4 + 8 = 18; actual shortages: 4 + 6 + 0 = 10.
    assert shortage_error(rows, "rop") == pytest.approx(1.8)
    assert days_to_breach_mae([make_row(actual_breach=True)], "rop") is None
    assert shortage_error(
        [
            make_row(
                actual_breach=True,
                predicted_shortage=5,
                actual_shortage=0,
            )
        ],
        "rop",
    ) is None
    assert format_metric(None) == "n/a"


def test_warning_days_groups_events_by_series_and_breach_date():
    series_a = uid(1)
    series_b = uid(2)
    rows = [
        # Event A: breach date 2026-01-10; earliest warning 2026-01-07 => 3 days.
        make_row(
            facility_id=series_a,
            as_of_date=date(2026, 1, 7),
            warned=True,
            actual_breach=True,
            actual_days_to_breach=3,
        ),
        make_row(
            facility_id=series_a,
            as_of_date=date(2026, 1, 8),
            warned=False,
            actual_breach=True,
            actual_days_to_breach=2,
        ),
        make_row(
            facility_id=series_a,
            as_of_date=date(2026, 1, 9),
            warned=True,
            actual_breach=True,
            actual_days_to_breach=1,
        ),
        # Event B for the same series: breach date 2026-01-20; missed.
        make_row(
            facility_id=series_a,
            as_of_date=date(2026, 1, 18),
            warned=False,
            actual_breach=True,
            actual_days_to_breach=2,
        ),
        make_row(
            facility_id=series_a,
            as_of_date=date(2026, 1, 19),
            warned=False,
            actual_breach=True,
            actual_days_to_breach=1,
        ),
        # Same breach date as event A but different series => separate event, 1 day.
        make_row(
            facility_id=series_b,
            as_of_date=date(2026, 1, 9),
            warned=True,
            actual_breach=True,
            actual_days_to_breach=1,
        ),
        make_row(
            facility_id=series_b,
            as_of_date=date(2026, 1, 7),
            warned=True,
            actual_breach=False,
        ),
    ]
    metrics = warning_days_metrics(rows, "rop")
    assert metrics.detected == 2
    assert metrics.missed == 1
    assert metrics.mean_days == pytest.approx(2.0)
    assert metrics.median_days == pytest.approx(2.0)

    empty = warning_days_metrics([], "rop")
    assert empty.detected == 0
    assert empty.missed == 0
    assert empty.mean_days is None
    assert empty.median_days is None


def test_warning_days_ignores_already_below_rows():
    metrics = warning_days_metrics(
        [
            make_row(
                already_below=True,
                warned=True,
                actual_breach=True,
                actual_days_to_breach=0,
            ),
            make_row(
                facility_id=uid(2),
                already_below=True,
                warned=True,
                actual_breach=True,
                actual_days_to_breach=0,
            ),
        ],
        "rop",
    )
    assert metrics.detected == 0
    assert metrics.missed == 0
    assert metrics.mean_days is None
    assert metrics.median_days is None


def test_bootstrap_intervals_hand_calculated_and_repeatable():
    constant_rows = []
    for facility in (uid(1), uid(2)):
        constant_rows.extend(
            [
                make_row(
                    facility_id=facility,
                    method="rop",
                    warned=True,
                    actual_breach=True,
                ),
                make_row(
                    facility_id=facility,
                    method="rop",
                    warned=False,
                    actual_breach=False,
                ),
                make_row(
                    facility_id=facility,
                    method="ma7",
                    warned=True,
                    actual_breach=True,
                ),
                make_row(
                    facility_id=facility,
                    method="ma7",
                    warned=False,
                    actual_breach=True,
                ),
                make_row(
                    facility_id=facility,
                    method="ma7",
                    already_below=True,
                    warned=True,
                    actual_breach=True,
                ),
            ]
        )
    intervals = bootstrap_intervals(
        constant_rows,
        ("rop", "ma7"),
        rounds=1000,
        seed=20260930,
    )
    assert intervals["rop"].precision == (pytest.approx(1.0), pytest.approx(1.0))
    assert intervals["rop"].recall == (pytest.approx(1.0), pytest.approx(1.0))
    assert intervals["ma7"].precision == (pytest.approx(1.0), pytest.approx(1.0))
    assert intervals["ma7"].recall == (pytest.approx(0.5), pytest.approx(0.5))
    assert intervals["ma7"].recall_diff_vs_rop == (
        pytest.approx(-0.5),
        pytest.approx(-0.5),
    )
    repeated = bootstrap_intervals(
        constant_rows,
        ("rop", "ma7"),
        rounds=1000,
        seed=20260930,
    )
    assert repeated == intervals

    variable_rows = []
    for facility, warned_pattern, actual_pattern in (
        (uid(11), (True, False), (True, False)),
        (uid(12), (False, False), (True, False)),
        (uid(13), (True, True), (True, False)),
    ):
        for warned, actual in zip(warned_pattern, actual_pattern):
            variable_rows.append(
                make_row(
                    facility_id=facility,
                    method="rop",
                    warned=warned,
                    actual_breach=actual,
                    actual_days_to_breach=3 if actual else None,
                )
            )
    first = bootstrap_intervals(variable_rows, ("rop",), rounds=1000, seed=1234)
    second = bootstrap_intervals(variable_rows, ("rop",), rounds=1000, seed=1234)
    assert first == second
    low, high = first["rop"].recall
    assert low is not None and high is not None
    assert 0.0 <= low < high <= 1.0


def test_redistribution_coverage_hand_calculated_and_donor_surplus_not_reused():
    medicine = uid(10)
    donor_a, donor_b, destination_c, destination_d, non_eligible = (
        uid(1),
        uid(2),
        uid(3),
        uid(4),
        uid(5),
    )
    rows = [
        # Donor A: surplus 30, actual demand 40 => after giving 25, 5 <= safety 30 (unsafe).
        make_row(
            facility_id=donor_a,
            medicine_id=medicine,
            stock=70,
            safety_stock=30,
            predicted_demand=10,
            actual_demand=40,
            predicted_shortage=0,
            actual_shortage=0,
        ),
        # Donor B: surplus 20, actual demand 0 => after giving 18, 22 > safety 10 (safe).
        make_row(
            facility_id=donor_b,
            medicine_id=medicine,
            stock=40,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
            predicted_shortage=0,
            actual_shortage=0,
        ),
        # Non-transfer-eligible facility with large surplus must not donate.
        make_row(
            facility_id=non_eligible,
            medicine_id=medicine,
            stock=100,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
            predicted_shortage=0,
            actual_shortage=0,
        ),
        # Destination C: predicted shortage 25, actual shortage 20.
        make_row(
            facility_id=destination_c,
            medicine_id=medicine,
            stock=10,
            safety_stock=10,
            predicted_demand=25,
            actual_demand=20,
            predicted_shortage=25,
            actual_shortage=20,
        ),
        # Destination D: predicted shortage 18, actual shortage 10.
        make_row(
            facility_id=destination_d,
            medicine_id=medicine,
            stock=12,
            safety_stock=10,
            predicted_demand=20,
            actual_demand=12,
            predicted_shortage=18,
            actual_shortage=10,
        ),
    ]
    metrics = redistribution_coverage(
        rows,
        "rop",
        {donor_a, donor_b, destination_c, destination_d},
    )
    # C takes 25 from A (A's remaining surplus becomes 5), then D takes 18 from B
    # (20 > A's remaining 5). A is not allowed to give its original 30 twice.
    assert metrics.covered_actual_shortage == pytest.approx(30.0)
    assert metrics.actual_shortage == pytest.approx(30.0)
    assert metrics.coverage == pytest.approx(1.0)
    assert metrics.donor_transfers == 2
    assert metrics.unsafe_donor_transfers == 1
    assert metrics.unsafe_donor_rate == pytest.approx(0.5)

    no_shortage = redistribution_coverage(
        [make_row(method="rop", stock=50, safety_stock=10, predicted_demand=5, actual_demand=5)],
        "rop",
        {uid(1)},
    )
    assert no_shortage.coverage is None
    assert no_shortage.unsafe_donor_rate is None
    assert format_metric(no_shortage.coverage) == "n/a"

    no_donor = redistribution_coverage(
        [
            make_row(
                method="rop",
                facility_id=uid(3),
                stock=10,
                safety_stock=10,
                predicted_demand=25,
                actual_demand=20,
                predicted_shortage=25,
                actual_shortage=20,
            )
        ],
        "rop",
        set(),
    )
    assert no_donor.coverage == 0.0
    assert no_donor.donor_transfers == 0
    assert no_donor.unsafe_donor_rate is None


def test_redistribution_donor_tie_matches_app_facility_id_tiebreak():
    medicine = uid(10)
    donor_low, donor_high, destination = uid(1), uid(2), uid(3)
    rows = [
        # Equal surplus 10. Larger str(facility_id) is uid(2), matching app max().
        make_row(
            facility_id=donor_low,
            medicine_id=medicine,
            stock=30,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=0,
            predicted_shortage=0,
            actual_shortage=0,
        ),
        make_row(
            facility_id=donor_high,
            medicine_id=medicine,
            stock=30,
            safety_stock=10,
            predicted_demand=10,
            actual_demand=15,
            predicted_shortage=0,
            actual_shortage=0,
        ),
        make_row(
            facility_id=destination,
            medicine_id=medicine,
            stock=10,
            safety_stock=10,
            predicted_demand=20,
            actual_demand=15,
            predicted_shortage=10,
            actual_shortage=10,
        ),
    ]
    metrics = redistribution_coverage(rows, "rop", {donor_low, donor_high})
    assert metrics.donor_transfers == 1
    assert metrics.unsafe_donor_transfers == 1
    assert metrics.unsafe_donor_rate == pytest.approx(1.0)


def test_forecast_error_metrics_read_only_and_matches_existing_models(db):
    facility = Facility(code="FE-F", name="Forecast Error Facility", is_active=True)
    medicine = Medicine(code="FE-M", generic_name="Paracetamol", unit_of_measure="unit")
    db.add_all([facility, medicine])
    db.flush()
    start = TODAY - timedelta(days=69)
    for offset in range(70):
        db.add(
            InventoryTransaction(
                facility_id=facility.id,
                medicine_id=medicine.id,
                transaction_type=InventoryTransactionType.CONSUMPTION,
                quantity=Decimal("10"),
                transaction_date=start + timedelta(days=offset),
                created_by=facility.id,
            )
        )
    db.flush()

    def snapshot():
        data = {}
        for table in Base.metadata.sorted_tables:
            rows = db.execute(select(table)).all()
            data[table.name] = sorted(repr(tuple(row)) for row in rows)
        return data

    before = snapshot()
    metrics = forecast_error_metrics(db)
    after = snapshot()
    assert after == before
    assert len(metrics) == 2
    by_model = {item["model"]: item for item in metrics}
    assert set(by_model) == {"MOVING_AVERAGE_7D", "RANDOM_FOREST"}
    for item in metrics:
        assert item["evaluated_series"] == 1
        assert item["observations"] == 14
        assert item["mae"] is not None
        assert item["rmse"] is not None
        assert item["wape"] is not None


def test_run_backtest_cli_as_of_sets_backtest_last_day(monkeypatch, tmp_path):
    from scripts import run_backtest as run_backtest_cli

    class DummySession:
        def __enter__(self):
            return object()

        def __exit__(self, *args):
            return False

    class DummyResult:
        rows = []
        series_count = 0
        skipped_windows = 0
        skipped_censored_windows = 0
        skipped_insufficient_history = 0

    captured = {}

    def fake_run_backtest(db, **kwargs):
        captured.update(kwargs)
        return DummyResult()

    monkeypatch.setattr(run_backtest_cli, "SessionLocal", lambda: DummySession())
    monkeypatch.setattr(run_backtest_cli, "run_backtest", fake_run_backtest)
    monkeypatch.setattr(run_backtest_cli, "write_csv", lambda result, path: 0)

    assert (
        run_backtest_cli.main(
            [
                "--days",
                "7",
                "--step",
                "7",
                "--methods",
                "rop",
                "--as-of",
                "2026-06-15",
                "--out",
                str(tmp_path / "out.csv"),
            ]
        )
        == 0
    )
    assert captured["today"] == date(2026, 6, 15)

    captured.clear()
    assert (
        run_backtest_cli.main(
            [
                "--days",
                "7",
                "--step",
                "7",
                "--methods",
                "rop",
                "--out",
                str(tmp_path / "out.csv"),
            ]
        )
        == 0
    )
    assert captured["today"] == date.today()


def test_build_evaluation_cli_as_of_sets_backtest_and_forecast_window(
    monkeypatch, tmp_path
):
    from app.services.backtest import BacktestResult
    from scripts import build_evaluation as build_eval

    class DummyScalars:
        def all(self):
            return [uid(1)]

    class DummyDb:
        def scalars(self, *args):
            return DummyScalars()

    class DummySession:
        def __enter__(self):
            return DummyDb()

        def __exit__(self, *args):
            return False

    as_of = date(2026, 6, 15)
    backtest_calls = []
    forecast_calls = []

    def fake_run_backtest(db, **kwargs):
        backtest_calls.append(kwargs)
        methods = tuple(kwargs["methods"])
        return BacktestResult(
            rows=[
                make_row(
                    method=method,
                    as_of_date=kwargs["today"],
                    warned=False,
                    actual_breach=False,
                )
                for method in methods
            ],
            skipped_windows=0,
            skipped_censored_windows=0,
            skipped_insufficient_history=0,
            series_count=1,
            as_of_dates=(kwargs["today"],),
            methods=methods,
        )

    def fake_forecast_error_metrics(db, **kwargs):
        forecast_calls.append(kwargs)
        return []

    monkeypatch.setattr(build_eval, "SessionLocal", lambda: DummySession())
    monkeypatch.setattr(
        build_eval,
        "consumption_date_range",
        lambda db: (date(2024, 1, 1), as_of),
    )
    monkeypatch.setattr(build_eval, "forecast_error_metrics", fake_forecast_error_metrics)
    monkeypatch.setattr(build_eval, "run_backtest", fake_run_backtest)
    monkeypatch.setattr(build_eval, "build_charts", lambda *args: [])

    assert (
        build_eval.main(
            [
                "--out-dir",
                str(tmp_path),
                "--as-of",
                as_of.isoformat(),
                "--days",
                "30",
                "--sample-size",
                "1",
                "--seed",
                "123",
                "--bootstrap-seed",
                "456",
                "--rounds",
                "10",
                "--workers",
                "1",
            ]
        )
        == 0
    )
    assert forecast_calls == [{"end": as_of, "workers": 1}]
    assert len(backtest_calls) == 3
    assert all(call["today"] == as_of for call in backtest_calls)
    markdown = (tmp_path / "results.md").read_text(encoding="utf-8")
    assert "**As-of date:** 2026-06-15" in markdown
    assert "**First consumption date:** 2024-01-01" in markdown
    assert "**Last consumption date:** 2026-06-15" in markdown
    assert "scripts/seed.py --as-of 2026-06-15" in markdown
    assert "--as-of 2026-06-15" in markdown
    assert "mix medicine units" in markdown
