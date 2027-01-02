from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_FLOOR, Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.core import (
    Batch,
    Facility,
    FacilityMedicinePolicy,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    Medicine,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    RedistributionRecommendation,
    RedistributionRecommendationStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RiskAssessment,
)
from app.services.audit import log_audit_event
from app.services.batches import usable_stock
from app.services.geo import facility_distance_km
from app.services.risk import calculate_risk, usable_forecast_points

CALCULATION_VERSION = "redistribution-1.2"
PLAN_CALCULATION_VERSION = "redistribution-1.3"
PLAN_MAX_DONORS = 3
PLAN_EXPIRY_WINDOW_DAYS = 90
PLAN_DONOR_MARGIN_DAYS = 3
DEFAULT_EXPIRY_HOURS = 24


@dataclass(frozen=True)
class FacilityStockPosition:
    facility_id: UUID
    medicine_id: UUID
    current_inventory: Decimal
    safety_stock: Decimal
    forecast_demand: Decimal
    incoming_stock: Decimal
    projected_end_inventory: Decimal
    available_surplus: Decimal
    calculated_shortage: Decimal


@dataclass(frozen=True)
class DonorPlanResult:
    destination_facility_id: UUID
    medicine_id: UUID
    planning_horizon_days: int
    destination_shortage_units: Decimal
    covered_quantity: Decimal
    uncovered_shortage: Decimal
    shortage_left_uncovered: Decimal
    recommendations: list[RedistributionRecommendation]
    calculation_version: str = PLAN_CALCULATION_VERSION


def _quantize(value: Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)


def _forecast_points(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    planning_horizon_days: int,
    forecast_run_id: UUID | None = None,
) -> list[ForecastPoint]:
    if forecast_run_id is not None:
        run = db.get(ForecastRun, forecast_run_id)
        if run is None or run.facility_id != facility_id or run.medicine_id != medicine_id:
            raise HTTPException(status_code=404, detail="Forecast run not found for facility and medicine")
    else:
        run = db.scalar(
            select(ForecastRun)
            .where(
                ForecastRun.facility_id == facility_id,
                ForecastRun.medicine_id == medicine_id,
                ForecastRun.status == ForecastRunStatus.COMPLETED,
            )
            .order_by(ForecastRun.generated_at.desc())
            .limit(1)
        )
    if run is None or run.status != ForecastRunStatus.COMPLETED:
        raise HTTPException(status_code=422, detail="No completed forecast run is available")

    today = date.today()
    points = usable_forecast_points(db, run, today)
    age = (today - run.forecast_start_date).days + 1
    points = points[:planning_horizon_days]
    if len(points) < planning_horizon_days - max(age, 0):
        raise HTTPException(
            status_code=422,
            detail=f"Forecast contains only {len(points)} daily points; {planning_horizon_days} are required",
        )
    return points


def _current_inventory(db: Session, facility_id: UUID, medicine_id: UUID) -> Decimal:
    return usable_stock(db, facility_id, medicine_id, date.today())


def calculate_stock_position(
    current_inventory: Decimal,
    safety_stock: Decimal,
    forecast_demand: Decimal,
    incoming_stock: Decimal = Decimal("0"),
    committed_in: Decimal = Decimal("0"),
    committed_out: Decimal = Decimal("0"),
    lowest_projected: Decimal | None = None,
) -> FacilityStockPosition:
    end = current_inventory + incoming_stock - forecast_demand
    lowest = (
        lowest_projected
        if lowest_projected is not None
        else min(current_inventory, end)
    )
    lowest = lowest - committed_out
    available_surplus = max(lowest - safety_stock, Decimal("0"))
    calculated_shortage = max(safety_stock - (lowest + committed_in), Decimal("0"))
    projected_end = end - committed_out + committed_in
    return FacilityStockPosition(
        facility_id=UUID(int=0),
        medicine_id=UUID(int=0),
        current_inventory=_quantize(current_inventory),
        safety_stock=_quantize(safety_stock),
        forecast_demand=_quantize(forecast_demand),
        incoming_stock=_quantize(incoming_stock),
        projected_end_inventory=_quantize(projected_end),
        available_surplus=_quantize(available_surplus),
        calculated_shortage=_quantize(calculated_shortage),
    )


def _confirmed_incoming_stock(
    db: Session, facility_id: UUID, medicine_id: UUID, start_date: date, end_date: date
) -> list[tuple[date, Decimal]]:
    rows = db.execute(
        select(
            PurchaseOrder.expected_delivery_date,
            PurchaseOrderItem.quantity_ordered - PurchaseOrderItem.quantity_received,
        )
        .join(PurchaseOrderItem, PurchaseOrderItem.purchase_order_id == PurchaseOrder.id)
        .where(
            PurchaseOrder.facility_id == facility_id,
            PurchaseOrder.status.in_((PurchaseOrderStatus.CONFIRMED, PurchaseOrderStatus.PARTIALLY_RECEIVED)),
            PurchaseOrder.expected_delivery_date >= start_date,
            PurchaseOrder.expected_delivery_date <= end_date,
            PurchaseOrderItem.medicine_id == medicine_id,
            PurchaseOrderItem.quantity_ordered > PurchaseOrderItem.quantity_received,
        )
    ).all()
    return [
        (delivery_date, Decimal(quantity))
        for delivery_date, quantity in rows
        if Decimal(quantity) > 0
    ]


def _open_commitments(db: Session, facility_id: UUID, medicine_id: UUID) -> tuple[Decimal, Decimal]:
    now = datetime.now(timezone.utc)
    active_transfer_exists = (
        select(RedistributionTransfer.id)
        .where(
            RedistributionTransfer.recommendation_id == RedistributionRecommendation.id,
            RedistributionTransfer.status.in_(
                (
                    RedistributionTransferStatus.APPROVED,
                    RedistributionTransferStatus.IN_TRANSIT,
                    RedistributionTransferStatus.COMPLETED,
                )
            ),
        )
        .exists()
    )
    open_recommendations = db.execute(
        select(
            RedistributionRecommendation.source_facility_id,
            RedistributionRecommendation.destination_facility_id,
            RedistributionRecommendation.recommended_quantity,
        ).where(
            RedistributionRecommendation.medicine_id == medicine_id,
            RedistributionRecommendation.status.in_(
                (
                    RedistributionRecommendationStatus.PENDING_REVIEW,
                    RedistributionRecommendationStatus.APPROVED,
                )
            ),
            RedistributionRecommendation.expires_at > now,
            (RedistributionRecommendation.source_facility_id == facility_id)
            | (RedistributionRecommendation.destination_facility_id == facility_id),
            ~active_transfer_exists,
        )
    ).all()
    committed_in = Decimal("0")
    committed_out = Decimal("0")
    for source_id, destination_id, quantity in open_recommendations:
        amount = Decimal(quantity)
        if source_id == facility_id:
            committed_out += amount
        if destination_id == facility_id:
            committed_in += amount

    transfers = db.execute(
        select(
            RedistributionTransfer.source_facility_id,
            RedistributionTransfer.destination_facility_id,
            RedistributionTransfer.quantity,
            RedistributionTransfer.status,
        ).where(
            RedistributionTransfer.medicine_id == medicine_id,
            (RedistributionTransfer.source_facility_id == facility_id)
            | (RedistributionTransfer.destination_facility_id == facility_id),
            RedistributionTransfer.status.in_(
                (
                    RedistributionTransferStatus.APPROVED,
                    RedistributionTransferStatus.IN_TRANSIT,
                )
            ),
        )
    ).all()
    for source_id, destination_id, quantity, status in transfers:
        amount = Decimal(quantity)
        if status == RedistributionTransferStatus.APPROVED:
            if source_id == facility_id:
                committed_out += amount
            if destination_id == facility_id:
                committed_in += amount
        elif status == RedistributionTransferStatus.IN_TRANSIT and destination_id == facility_id:
            committed_in += amount
    return committed_in, committed_out


def _get_position(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    planning_horizon_days: int,
    forecast_run_id: UUID | None,
) -> FacilityStockPosition:
    facility = db.scalar(select(Facility).where(Facility.id == facility_id, Facility.is_active.is_(True)))
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found or inactive")
    policy = db.scalar(
        select(FacilityMedicinePolicy).where(
            FacilityMedicinePolicy.facility_id == facility_id,
            FacilityMedicinePolicy.medicine_id == medicine_id,
        )
    )
    if policy is None:
        raise HTTPException(status_code=422, detail="Facility medicine policy is not configured")
    points = _forecast_points(db, facility_id, medicine_id, planning_horizon_days, forecast_run_id)
    forecast_demand = sum((Decimal(point.predicted_demand) for point in points), Decimal("0"))
    current = _current_inventory(db, facility_id, medicine_id)
    incoming = _confirmed_incoming_stock(db, facility_id, medicine_id, points[0].target_date, points[-1].target_date)
    risk = calculate_risk(
        assessment_date=date.today(),
        inventory_on_hand=current,
        safety_stock=Decimal(policy.safety_stock),
        forecast_points=[(point.target_date, Decimal(point.predicted_demand)) for point in points],
        incoming_schedule=incoming,
    )
    incoming_total = sum((quantity for _, quantity in incoming), Decimal("0"))
    committed_in, committed_out = _open_commitments(db, facility_id, medicine_id)
    raw = calculate_stock_position(
        current,
        Decimal(policy.safety_stock),
        forecast_demand,
        incoming_stock=incoming_total,
        committed_in=committed_in,
        committed_out=committed_out,
        lowest_projected=risk.minimum_projected_stock,
    )
    return FacilityStockPosition(
        facility_id=facility_id,
        medicine_id=medicine_id,
        current_inventory=raw.current_inventory,
        safety_stock=raw.safety_stock,
        forecast_demand=raw.forecast_demand,
        incoming_stock=raw.incoming_stock,
        projected_end_inventory=raw.projected_end_inventory,
        available_surplus=raw.available_surplus,
        calculated_shortage=raw.calculated_shortage,
    )


def _latest_risk_assessment(db: Session, facility_id: UUID, medicine_id: UUID) -> RiskAssessment | None:
    return db.scalar(
        select(RiskAssessment)
        .where(
            RiskAssessment.facility_id == facility_id,
            RiskAssessment.medicine_id == medicine_id,
        )
        .order_by(RiskAssessment.assessed_at.desc())
        .limit(1)
    )


def get_surplus_candidates(db: Session, medicine_id: UUID, planning_horizon_days: int) -> list[FacilityStockPosition]:
    facilities = db.scalars(select(Facility).where(Facility.is_active.is_(True), Facility.transfer_eligible.is_(True)).order_by(Facility.code)).all()
    candidates: list[FacilityStockPosition] = []
    for facility in facilities:
        try:
            position = _get_position(db, facility.id, medicine_id, planning_horizon_days, None)
        except HTTPException:
            continue
        if position.available_surplus > 0:
            candidates.append(position)
    return candidates


def get_shortage_candidates(db: Session, medicine_id: UUID, planning_horizon_days: int) -> list[FacilityStockPosition]:
    facilities = db.scalars(select(Facility).where(Facility.is_active.is_(True)).order_by(Facility.code)).all()
    candidates: list[FacilityStockPosition] = []
    for facility in facilities:
        try:
            position = _get_position(db, facility.id, medicine_id, planning_horizon_days, None)
        except HTTPException:
            continue
        if position.calculated_shortage > 0:
            candidates.append(position)
    return candidates


def generate_recommendation(
    db: Session,
    destination_facility_id: UUID,
    medicine_id: UUID,
    planning_horizon_days: int,
    created_by: UUID,
    source_facility_id: UUID | None = None,
    destination_forecast_run_id: UUID | None = None,
) -> RedistributionRecommendation:
    medicine = db.scalar(
        select(Medicine)
        .where(Medicine.id == medicine_id, Medicine.is_active.is_(True))
        .with_for_update(key_share=True)
    )
    destination = db.scalar(
        select(Facility).where(Facility.id == destination_facility_id, Facility.is_active.is_(True))
    )
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found or inactive")
    if destination is None:
        raise HTTPException(status_code=404, detail="Destination facility not found or inactive")
    if not destination.transfer_eligible:
        raise HTTPException(status_code=422, detail="Facility is outside the demonstration redistribution network")

    destination_position = _get_position(
        db, destination_facility_id, medicine_id, planning_horizon_days, destination_forecast_run_id
    )
    destination_risk = _latest_risk_assessment(db, destination_facility_id, medicine_id)

    if destination_position.calculated_shortage <= 0:
        raise HTTPException(
            status_code=422,
            detail="Destination has no calculated shortage for the planning horizon after open recommendations and transfers",
        )

    source_ids = [source_facility_id] if source_facility_id else [f.id for f in db.scalars(select(Facility).where(Facility.is_active.is_(True), Facility.transfer_eligible.is_(True))).all()]
    source_candidates: list[FacilityStockPosition] = []
    for candidate_id in source_ids:
        if candidate_id == destination_facility_id:
            continue
        candidate_facility = db.get(Facility, candidate_id)
        if candidate_facility is None or not candidate_facility.transfer_eligible:
            continue
        try:
            position = _get_position(db, candidate_id, medicine_id, planning_horizon_days, None)
        except HTTPException:
            continue
        if position.available_surplus > 0:
            source_candidates.append(position)

    if not source_candidates:
        raise HTTPException(status_code=422, detail="NO_FEASIBLE_DONOR: No eligible facility has available surplus")

    # Deterministic operational choice: donor with the largest feasible surplus.
    source_position = max(source_candidates, key=lambda item: (item.available_surplus, str(item.facility_id)))
    quantity = _quantize(min(source_position.available_surplus, destination_position.calculated_shortage))
    if quantity <= 0:
        raise HTTPException(status_code=422, detail="Calculated recommendation quantity is zero")

    constraints = {
        "same_medicine": True,
        "source_is_active": True,
        "destination_is_active": True,
        "source_has_policy": True,
        "destination_has_policy": True,
        "source_has_forecast": True,
        "destination_has_forecast": True,
        "source_keeps_safety_stock": quantity <= source_position.available_surplus,
        "quantity_within_destination_need": quantity <= destination_position.calculated_shortage,
        "source_not_destination": source_position.facility_id != destination_facility_id,
    }
    constraints["recommendation_feasible"] = all(constraints.values())
    if not constraints["recommendation_feasible"]:
        raise HTTPException(status_code=422, detail="Redistribution constraints are not satisfied")

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=DEFAULT_EXPIRY_HOURS)
    recommendation = RedistributionRecommendation(
        source_facility_id=source_position.facility_id,
        destination_facility_id=destination_facility_id,
        medicine_id=medicine_id,
        destination_risk_assessment_id=destination_risk.id if destination_risk else None,
        status=RedistributionRecommendationStatus.PENDING_REVIEW,
        planning_horizon_days=planning_horizon_days,
        source_surplus_units=source_position.available_surplus,
        destination_shortage_units=destination_position.calculated_shortage,
        recommended_quantity=quantity,
        source_inventory_before=source_position.current_inventory,
        destination_inventory_before=destination_position.current_inventory,
        source_safety_stock=source_position.safety_stock,
        destination_safety_stock=destination_position.safety_stock,
        source_projected_end_inventory=source_position.projected_end_inventory,
        destination_projected_end_inventory=destination_position.projected_end_inventory,
        constraint_results=constraints | {"calculation_version": CALCULATION_VERSION},
        expires_at=expires_at,
        created_by=created_by,
    )
    db.add(recommendation)
    db.commit()
    db.refresh(recommendation)
    return recommendation


def _plan_reason(
    rank: int,
    expiry_date: date | None,
    distance_km: float | None,
) -> str:
    if expiry_date is not None:
        return (
            f"Rank {rank}: donor has an unexpired batch expiring within 90 days "
            f"({expiry_date.isoformat()}); earliest expiry is considered before distance."
        )
    if distance_km is not None:
        return (
            f"Rank {rank}: nearest available donor after expiring stock "
            f"({distance_km:.2f} km straight-line)."
        )
    return (
        f"Rank {rank}: selected after donors with coordinates because facility "
        "coordinates are unavailable."
    )


def _build_plan_recommendation(
    *,
    source_position: FacilityStockPosition,
    destination_position: FacilityStockPosition,
    destination_risk_id: UUID | None,
    planning_horizon_days: int,
    quantity: Decimal,
    created_by: UUID,
    expires_at: datetime,
    rank: int,
    reason: str,
    distance_km: float | None,
    expiry_date_used: date | None,
    uncovered_shortage: Decimal,
    plan_surplus: Decimal,
    margin_units: Decimal,
) -> RedistributionRecommendation:
    constraints = {
        "same_medicine": True,
        "source_is_active": True,
        "destination_is_active": True,
        "source_has_policy": True,
        "destination_has_policy": True,
        "source_has_forecast": True,
        "destination_has_forecast": True,
        "source_keeps_safety_stock": quantity <= plan_surplus,
        "quantity_within_destination_need": quantity <= destination_position.calculated_shortage,
        "source_not_destination": (
            source_position.facility_id != destination_position.facility_id
        ),
    }
    constraints["recommendation_feasible"] = all(constraints.values())
    if not constraints["recommendation_feasible"]:
        raise HTTPException(status_code=422, detail="Redistribution constraints are not satisfied")

    metadata = {
        "rank": rank,
        "reason": reason,
        "distance_km": None if distance_km is None else round(distance_km, 6),
        "expiry_date_used": (
            expiry_date_used.isoformat() if expiry_date_used is not None else None
        ),
        "uncovered_shortage": float(uncovered_shortage),
        "shortage_left_uncovered": float(uncovered_shortage),
        "donor_margin_days": PLAN_DONOR_MARGIN_DAYS,
        "donor_margin_units": float(margin_units),
        "plan_surplus_units": float(plan_surplus),
        "calculation_version": PLAN_CALCULATION_VERSION,
    }
    return RedistributionRecommendation(
        source_facility_id=source_position.facility_id,
        destination_facility_id=destination_position.facility_id,
        medicine_id=destination_position.medicine_id,
        destination_risk_assessment_id=destination_risk_id,
        status=RedistributionRecommendationStatus.PENDING_REVIEW,
        planning_horizon_days=planning_horizon_days,
        source_surplus_units=plan_surplus,
        destination_shortage_units=destination_position.calculated_shortage,
        recommended_quantity=quantity,
        source_inventory_before=source_position.current_inventory,
        destination_inventory_before=destination_position.current_inventory,
        source_safety_stock=source_position.safety_stock,
        destination_safety_stock=destination_position.safety_stock,
        source_projected_end_inventory=source_position.projected_end_inventory,
        destination_projected_end_inventory=destination_position.projected_end_inventory,
        constraint_results=constraints | metadata,
        expires_at=expires_at,
        created_by=created_by,
    )


def generate_donor_plan(
    db: Session,
    destination_facility_id: UUID,
    medicine_id: UUID,
    planning_horizon_days: int,
    created_by: UUID,
    destination_forecast_run_id: UUID | None = None,
) -> DonorPlanResult:
    """Create a deterministic multi-donor plan atomically for one destination."""
    try:
        medicine = db.scalar(
            select(Medicine)
            .where(Medicine.id == medicine_id, Medicine.is_active.is_(True))
            .with_for_update()
        )
        destination = db.scalar(
            select(Facility).where(
                Facility.id == destination_facility_id,
                Facility.is_active.is_(True),
            )
        )
        if medicine is None:
            raise HTTPException(status_code=404, detail="Medicine not found or inactive")
        if destination is None:
            raise HTTPException(
                status_code=404,
                detail="Destination facility not found or inactive",
            )
        if not destination.transfer_eligible:
            raise HTTPException(
                status_code=422,
                detail="Facility is outside the demonstration redistribution network",
            )

        destination_position = _get_position(
            db,
            destination_facility_id,
            medicine_id,
            planning_horizon_days,
            destination_forecast_run_id,
        )
        destination_risk = _latest_risk_assessment(db, destination_facility_id, medicine_id)
        if destination_position.calculated_shortage <= 0:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Destination has no calculated shortage for the planning horizon "
                    "after open recommendations and transfers"
                ),
            )

        candidate_facilities = db.scalars(
            select(Facility).where(
                Facility.is_active.is_(True),
                Facility.transfer_eligible.is_(True),
            )
        ).all()
        source_candidates: list[
            tuple[FacilityStockPosition, Facility, Decimal, Decimal]
        ] = []
        for candidate_facility in candidate_facilities:
            if candidate_facility.id == destination_facility_id:
                continue
            try:
                position = _get_position(
                    db,
                    candidate_facility.id,
                    medicine_id,
                    planning_horizon_days,
                    None,
                )
            except HTTPException:
                continue
            if position.available_surplus <= 0:
                continue
            if planning_horizon_days > 0:
                margin_units = _quantize(
                    Decimal(PLAN_DONOR_MARGIN_DAYS)
                    * position.forecast_demand
                    / Decimal(planning_horizon_days)
                )
            else:
                margin_units = _quantize(Decimal("0"))
            plan_surplus = max(
                position.available_surplus - margin_units, Decimal("0")
            )
            if plan_surplus > 0:
                source_candidates.append(
                    (position, candidate_facility, margin_units, plan_surplus)
                )

        if not source_candidates:
            raise HTTPException(
                status_code=422,
                detail="NO_FEASIBLE_DONOR: No eligible facility has available surplus",
            )

        today = date.today()
        candidate_ids = [
            position.facility_id for position, _, _, _ in source_candidates
        ]
        expiry_rows = db.execute(
            select(Batch.facility_id, func.min(Batch.expiry_date))
            .where(
                Batch.medicine_id == medicine_id,
                Batch.facility_id.in_(candidate_ids),
                Batch.quantity > 0,
                Batch.expiry_date >= today,
                Batch.expiry_date <= today + timedelta(days=PLAN_EXPIRY_WINDOW_DAYS),
            )
            .group_by(Batch.facility_id)
        ).all()
        earliest_expiry = {facility_id: expiry for facility_id, expiry in expiry_rows}

        ranked_donors: list[
            tuple[
                FacilityStockPosition,
                Facility,
                date | None,
                float | None,
                Decimal,
                Decimal,
            ]
        ] = []
        for position, facility, margin_units, plan_surplus in source_candidates:
            expiry_date = earliest_expiry.get(position.facility_id)
            distance_km = facility_distance_km(
                destination.latitude,
                destination.longitude,
                facility.latitude,
                facility.longitude,
            )
            ranked_donors.append(
                (
                    position,
                    facility,
                    expiry_date,
                    distance_km,
                    margin_units,
                    plan_surplus,
                )
            )

        def donor_order(
            item: tuple[
                FacilityStockPosition,
                Facility,
                date | None,
                float | None,
                Decimal,
                Decimal,
            ],
        ) -> tuple:
            position, _, expiry_date, distance_km, _, plan_surplus = item
            expiry_key = (
                (0, expiry_date.toordinal()) if expiry_date is not None else (1, 0)
            )
            distance_key = (
                (0, distance_km) if distance_km is not None else (1, 0.0)
            )
            return (
                expiry_key,
                distance_key,
                -plan_surplus,
                str(position.facility_id),
            )

        ranked_donors.sort(key=donor_order)
        remaining_shortage = destination_position.calculated_shortage
        selected: list[
            tuple[
                FacilityStockPosition,
                Decimal,
                date | None,
                float | None,
                str,
                int,
                Decimal,
                Decimal,
            ]
        ] = []
        for (
            position,
            _,
            expiry_date,
            distance_km,
            margin_units,
            plan_surplus,
        ) in ranked_donors:
            if len(selected) >= PLAN_MAX_DONORS or remaining_shortage < Decimal("1"):
                break
            quantity = _quantize(min(plan_surplus, remaining_shortage))
            if quantity < Decimal("1"):
                continue
            rank = len(selected) + 1
            selected.append(
                (
                    position,
                    quantity,
                    expiry_date,
                    distance_km,
                    _plan_reason(rank, expiry_date, distance_km),
                    rank,
                    plan_surplus,
                    margin_units,
                )
            )
            remaining_shortage -= quantity

        if not selected:
            raise HTTPException(
                status_code=422,
                detail=(
                    "NO_FEASIBLE_DONOR: No donor has at least one unit of available surplus"
                ),
            )

        uncovered_shortage = _quantize(max(remaining_shortage, Decimal("0")))
        covered_quantity = _quantize(
            destination_position.calculated_shortage - uncovered_shortage
        )
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=DEFAULT_EXPIRY_HOURS)
        recommendations: list[RedistributionRecommendation] = []
        for (
            source_position,
            quantity,
            expiry_date,
            distance_km,
            reason,
            rank,
            plan_surplus,
            margin_units,
        ) in selected:
            recommendation = _build_plan_recommendation(
                source_position=source_position,
                destination_position=destination_position,
                destination_risk_id=destination_risk.id if destination_risk else None,
                planning_horizon_days=planning_horizon_days,
                quantity=quantity,
                created_by=created_by,
                expires_at=expires_at,
                rank=rank,
                reason=reason,
                distance_km=distance_km,
                expiry_date_used=expiry_date,
                uncovered_shortage=uncovered_shortage,
                plan_surplus=plan_surplus,
                margin_units=margin_units,
            )
            db.add(recommendation)
            recommendations.append(recommendation)
        db.commit()
        for recommendation in recommendations:
            db.refresh(recommendation)
    except Exception:
        db.rollback()
        raise

    return DonorPlanResult(
        destination_facility_id=destination_facility_id,
        medicine_id=medicine_id,
        planning_horizon_days=planning_horizon_days,
        destination_shortage_units=destination_position.calculated_shortage,
        covered_quantity=covered_quantity,
        uncovered_shortage=uncovered_shortage,
        shortage_left_uncovered=uncovered_shortage,
        recommendations=recommendations,
    )


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def decide_recommendation(
    db: Session,
    recommendation_id: UUID,
    approved: bool,
    reviewer_id: UUID,
    note: str | None,
) -> RedistributionRecommendation:
    recommendation = db.get(RedistributionRecommendation, recommendation_id)
    if recommendation is None:
        raise HTTPException(status_code=404, detail="Redistribution recommendation not found")
    if recommendation.status != RedistributionRecommendationStatus.PENDING_REVIEW:
        raise HTTPException(status_code=409, detail=f"Recommendation is already {recommendation.status.value}")
    now = datetime.now(timezone.utc)
    if _ensure_utc(recommendation.expires_at) <= now:
        recommendation.status = RedistributionRecommendationStatus.EXPIRED
        recommendation.reviewed_by = reviewer_id
        recommendation.reviewed_at = now
        recommendation.review_note = "Recommendation expired before decision."
        db.commit()
        raise HTTPException(status_code=409, detail="Redistribution recommendation has expired")

    prev_status = recommendation.status.value
    if approved:
        # Revalidate the critical conditions against current stock and policy before approval.
        source = _current_inventory(db, recommendation.source_facility_id, recommendation.medicine_id)
        destination = _current_inventory(db, recommendation.destination_facility_id, recommendation.medicine_id)
        source_policy = db.scalar(
            select(FacilityMedicinePolicy).where(
                FacilityMedicinePolicy.facility_id == recommendation.source_facility_id,
                FacilityMedicinePolicy.medicine_id == recommendation.medicine_id,
            )
        )
        destination_policy = db.scalar(
            select(FacilityMedicinePolicy).where(
                FacilityMedicinePolicy.facility_id == recommendation.destination_facility_id,
                FacilityMedicinePolicy.medicine_id == recommendation.medicine_id,
            )
        )
        if source_policy is None or destination_policy is None:
            raise HTTPException(status_code=409, detail="Recommendation is stale: policy configuration changed")
        if source - recommendation.recommended_quantity < Decimal(source_policy.safety_stock):
            raise HTTPException(status_code=409, detail="Recommendation is stale: donor would fall below safety stock")
        if destination < 0:
            raise HTTPException(status_code=409, detail="Recommendation is stale: destination inventory is invalid")
        recommendation.constraint_results = {
            **recommendation.constraint_results,
            "approval_source_inventory": str(source),
            "approval_destination_inventory": str(destination),
            "revalidated_at": now.isoformat(),
        }
        recommendation.status = RedistributionRecommendationStatus.APPROVED
        recommendation.expires_at = now + timedelta(hours=DEFAULT_EXPIRY_HOURS)
        action = "RECOMMENDATION_APPROVED"
    else:
        recommendation.status = RedistributionRecommendationStatus.REJECTED
        action = "RECOMMENDATION_REJECTED"

    recommendation.reviewed_by = reviewer_id
    recommendation.reviewed_at = now
    recommendation.review_note = note

    log_audit_event(
        db=db,
        user_id=reviewer_id,
        action=action,
        entity_type="redistribution_recommendation",
        entity_id=recommendation.id,
        previous_state={"status": prev_status},
        new_state={"status": recommendation.status.value},
        details={"note": note, "recommended_quantity": str(recommendation.recommended_quantity)},
    )

    db.commit()
    db.refresh(recommendation)
    return recommendation
