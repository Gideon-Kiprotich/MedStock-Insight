from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    ForecastPoint,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    Medicine,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RiskAssessment,
    RiskLevel,
)
from app.services import alerts
from app.services.batches import expired_batch_quantity

logger = logging.getLogger(__name__)

CALCULATION_VERSION = "1.3"
TRANSFER_TRANSIT_DAYS = 2
CRITICAL_BREACH_DAYS = 5
HIGH_BREACH_DAYS = 10
MEDIUM_BREACH_DAYS = 15
MAX_FORECAST_AGE_DAYS = 3


@dataclass(frozen=True)
class RiskCalculation:
    risk_level: RiskLevel
    currently_out_of_stock: bool
    days_to_breach: int | None
    projected_breach_date: date | None
    projected_stockout_date: date | None
    projected_shortage_units: Decimal
    incoming_stock_quantity: Decimal
    transfer_in_quantity: Decimal
    transfer_out_quantity: Decimal
    minimum_projected_stock: Decimal


def get_transfer_schedules(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    today: date,
    forecast_start: date,
    forecast_end: date,
) -> tuple[list[tuple[date, Decimal]], list[tuple[date, Decimal]]]:
    """Return open incoming transfer arrivals and reserved outgoing quantities."""
    rows = db.execute(
        select(
            RedistributionTransfer.source_facility_id,
            RedistributionTransfer.destination_facility_id,
            RedistributionTransfer.status,
            RedistributionTransfer.quantity,
            RedistributionTransfer.dispatched_at,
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
    incoming_by_date: dict[date, Decimal] = {}
    outgoing_total = Decimal("0")
    tomorrow = today + timedelta(days=1)
    for source_id, destination_id, status, quantity, dispatched_at in rows:
        amount = Decimal(quantity)
        if amount <= 0:
            continue
        if source_id == facility_id and status == RedistributionTransferStatus.APPROVED:
            outgoing_total += amount
        if destination_id != facility_id:
            continue
        if status == RedistributionTransferStatus.APPROVED:
            arrival = today + timedelta(days=TRANSFER_TRANSIT_DAYS)
        else:
            dispatch_date = dispatched_at.date() if dispatched_at is not None else today
            arrival = max(
                dispatch_date + timedelta(days=TRANSFER_TRANSIT_DAYS),
                tomorrow,
            )
        arrival = max(arrival, forecast_start)
        if arrival > forecast_end:
            continue
        incoming_by_date[arrival] = incoming_by_date.get(arrival, Decimal("0")) + amount
    incoming_schedule = sorted(incoming_by_date.items())
    outgoing_schedule = (
        [(forecast_start, outgoing_total)] if outgoing_total > 0 else []
    )
    return incoming_schedule, outgoing_schedule


def classify_risk(days_to_breach: int | None, currently_out_of_stock: bool) -> RiskLevel:
    if (
        currently_out_of_stock
        or days_to_breach is not None
        and days_to_breach <= CRITICAL_BREACH_DAYS
    ):
        return RiskLevel.CRITICAL
    if days_to_breach is not None and days_to_breach <= HIGH_BREACH_DAYS:
        return RiskLevel.HIGH
    if days_to_breach is not None and days_to_breach <= MEDIUM_BREACH_DAYS:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def calculate_risk(
    *,
    assessment_date: date,
    inventory_on_hand: Decimal,
    safety_stock: Decimal,
    forecast_points: list[tuple[date, Decimal]],
    incoming_schedule: list[tuple[date, Decimal]] | None = None,
    transfer_in_schedule: list[tuple[date, Decimal]] | None = None,
    outgoing_schedule: list[tuple[date, Decimal]] | None = None,
) -> RiskCalculation:
    incoming_schedule = incoming_schedule or []
    incoming_by_date: dict[date, Decimal] = {}
    for delivery_date, quantity in incoming_schedule:
        incoming_by_date[delivery_date] = incoming_by_date.get(delivery_date, Decimal("0")) + quantity
    transfer_in_by_date: dict[date, Decimal] = {}
    for delivery_date, quantity in transfer_in_schedule or []:
        transfer_in_by_date[delivery_date] = (
            transfer_in_by_date.get(delivery_date, Decimal("0")) + quantity
        )
    outgoing_by_date: dict[date, Decimal] = {}
    for delivery_date, quantity in outgoing_schedule or []:
        outgoing_by_date[delivery_date] = (
            outgoing_by_date.get(delivery_date, Decimal("0")) + quantity
        )

    currently_out = inventory_on_hand <= 0
    current_breach = inventory_on_hand <= safety_stock
    breach_date: date | None = assessment_date if current_breach else None
    stockout_date: date | None = assessment_date if currently_out else None
    projected = inventory_on_hand
    minimum_projected = inventory_on_hand
    total_incoming = Decimal("0")
    total_transfer_in = Decimal("0")
    total_transfer_out = Decimal("0")

    for target_date, demand in forecast_points:
        incoming = incoming_by_date.get(target_date, Decimal("0"))
        transfer_in = transfer_in_by_date.get(target_date, Decimal("0"))
        transfer_out = outgoing_by_date.get(target_date, Decimal("0"))
        total_incoming += incoming
        total_transfer_in += transfer_in
        total_transfer_out += transfer_out
        projected = projected + incoming + transfer_in - transfer_out - demand
        minimum_projected = min(minimum_projected, projected)

        if breach_date is None and projected <= safety_stock:
            breach_date = target_date
        if stockout_date is None and projected <= 0:
            stockout_date = target_date

    if breach_date is None:
        days_to_breach = None
    else:
        days_to_breach = max(0, (breach_date - assessment_date).days)

    projected_shortage = max(Decimal("0"), safety_stock - minimum_projected)
    risk_level = classify_risk(days_to_breach, currently_out)
    return RiskCalculation(
        risk_level=risk_level,
        currently_out_of_stock=currently_out,
        days_to_breach=days_to_breach,
        projected_breach_date=breach_date,
        projected_stockout_date=stockout_date,
        projected_shortage_units=projected_shortage,
        incoming_stock_quantity=total_incoming,
        transfer_in_quantity=total_transfer_in,
        transfer_out_quantity=total_transfer_out,
        minimum_projected_stock=minimum_projected,
    )


def _get_forecast_run(
    db: Session, facility_id: UUID, medicine_id: UUID, forecast_run_id: UUID | None
) -> ForecastRun:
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
        if run is None:
            raise HTTPException(status_code=422, detail="No completed forecast run is available")
    if run.status != ForecastRunStatus.COMPLETED:
        raise HTTPException(status_code=422, detail="Selected forecast run is not completed")
    return run


def usable_forecast_points(db: Session, run: ForecastRun, today: date) -> list[ForecastPoint]:
    generated_on = run.forecast_start_date - timedelta(days=1)
    if (today - generated_on).days > MAX_FORECAST_AGE_DAYS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Forecast is stale: generated on {generated_on.isoformat()}. "
                "Generate a new forecast first."
            ),
        )
    points = list(
        db.scalars(
            select(ForecastPoint)
            .where(
                ForecastPoint.forecast_run_id == run.id,
                ForecastPoint.target_date >= today,
            )
            .order_by(ForecastPoint.target_date)
        ).all()
    )
    if not points:
        raise HTTPException(
            status_code=422,
            detail=(
                "Forecast is stale: it has no daily points from today onwards. "
                "Generate a new forecast first."
            ),
        )
    return points


def generate_risk_assessment(
    db: Session, facility_id: UUID, medicine_id: UUID, forecast_run_id: UUID | None = None,
    assessment_date: date | None = None, commit: bool = True,
) -> RiskAssessment:
    facility = db.scalar(select(Facility).where(Facility.id == facility_id, Facility.is_active.is_(True)))
    medicine = db.scalar(select(Medicine).where(Medicine.id == medicine_id, Medicine.is_active.is_(True)))
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found")
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found")

    policy = db.scalar(
        select(FacilityMedicinePolicy).where(
            FacilityMedicinePolicy.facility_id == facility_id,
            FacilityMedicinePolicy.medicine_id == medicine_id,
        )
    )
    if policy is None:
        raise HTTPException(status_code=422, detail="Facility medicine policy is not configured")

    balance = db.scalar(
        select(InventoryBalance).where(
            InventoryBalance.facility_id == facility_id,
            InventoryBalance.medicine_id == medicine_id,
        )
    )
    inventory_on_hand = Decimal(balance.quantity_on_hand) if balance else Decimal("0")
    today = assessment_date or date.today()
    expired_quantity = expired_batch_quantity(db, facility_id, medicine_id, today)
    usable_inventory = max(inventory_on_hand - expired_quantity, Decimal("0"))
    run = _get_forecast_run(db, facility_id, medicine_id, forecast_run_id)
    points = usable_forecast_points(db, run, today)

    end_date = points[-1].target_date
    incoming_rows = db.execute(
        select(PurchaseOrder.expected_delivery_date, (PurchaseOrderItem.quantity_ordered - PurchaseOrderItem.quantity_received))
        .join(PurchaseOrderItem, PurchaseOrderItem.purchase_order_id == PurchaseOrder.id)
        .where(
            PurchaseOrder.facility_id == facility_id,
            PurchaseOrder.status.in_((PurchaseOrderStatus.CONFIRMED, PurchaseOrderStatus.PARTIALLY_RECEIVED)),
            PurchaseOrder.expected_delivery_date >= points[0].target_date,
            PurchaseOrder.expected_delivery_date <= end_date,
            PurchaseOrderItem.medicine_id == medicine_id,
            PurchaseOrderItem.quantity_ordered > PurchaseOrderItem.quantity_received,
        )
    ).all()
    incoming_schedule = [
        (delivery_date, Decimal(quantity))
        for delivery_date, quantity in incoming_rows
        if Decimal(quantity) > 0
    ]
    transfer_in_schedule, outgoing_schedule = get_transfer_schedules(
        db,
        facility_id,
        medicine_id,
        today,
        points[0].target_date,
        end_date,
    )

    calculation = calculate_risk(
        assessment_date=today,
        inventory_on_hand=usable_inventory,
        safety_stock=Decimal(policy.safety_stock),
        forecast_points=[(point.target_date, Decimal(point.predicted_demand)) for point in points],
        incoming_schedule=incoming_schedule,
        transfer_in_schedule=transfer_in_schedule,
        outgoing_schedule=outgoing_schedule,
    )

    assessment = RiskAssessment(
        facility_id=facility_id,
        medicine_id=medicine_id,
        forecast_run_id=run.id,
        risk_level=calculation.risk_level,
        currently_out_of_stock=calculation.currently_out_of_stock,
        days_to_breach=calculation.days_to_breach,
        projected_breach_date=calculation.projected_breach_date,
        projected_stockout_date=calculation.projected_stockout_date,
        projected_shortage_units=calculation.projected_shortage_units,
        inventory_on_hand=inventory_on_hand,
        expired_quantity=expired_quantity,
        safety_stock=Decimal(policy.safety_stock),
        reorder_point=Decimal(policy.reorder_point),
        incoming_stock_quantity=calculation.incoming_stock_quantity,
        transfer_in_quantity=calculation.transfer_in_quantity,
        transfer_out_quantity=calculation.transfer_out_quantity,
        forecast_horizon_days=run.horizon_days,
        calculation_version=CALCULATION_VERSION,
        lead_time_days=policy.lead_time_days,
    )
    db.add(assessment)
    db.flush()
    try:
        with db.begin_nested():
            alerts.sync_risk_alert(db, facility_id, medicine_id, today=today)
    except Exception:
        logger.exception(
            "Failed to synchronize stockout risk alert for facility %s medicine %s",
            facility_id,
            medicine_id,
        )
    if commit:
        db.commit()
        db.refresh(assessment)
    return assessment
