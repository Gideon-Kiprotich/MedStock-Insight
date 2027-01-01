from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    ForecastRun,
    ForecastRunStatus,
    InventoryBalance,
    InventoryTransactionType,
    Medicine,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderReceipt,
    PurchaseOrderStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RoleCode,
    User,
)
from app.schemas.inventory import InventoryTransactionCreate
from app.schemas.ordering import (
    ExpectedDateUpdate,
    PurchaseOrderCancel,
    PurchaseOrderCreate,
    PurchaseOrderReceive,
)
from app.services.audit import log_audit_event
from app.services.inventory import record_inventory_transaction
from app.services.risk import usable_forecast_points

REVIEW_PERIOD_DAYS = 14
OPEN_ORDER_STATUSES = (
    PurchaseOrderStatus.CONFIRMED,
    PurchaseOrderStatus.PARTIALLY_RECEIVED,
)
FOUR_PLACES = Decimal("0.0001")


@dataclass(frozen=True)
class OrderSuggestion:
    facility_id: UUID
    medicine_id: UUID
    review_period_days: int
    lead_time_days: int
    planning_horizon_days: int
    forecast_run_id: UUID
    forecast_days_available: int
    forecast_days_used: int
    used_average_daily_demand: bool
    average_daily_demand: Decimal
    forecast_demand: Decimal
    demand_over_planning_period: Decimal
    safety_stock: Decimal
    inventory_on_hand: Decimal
    on_hand: Decimal
    open_order_remaining: Decimal
    incoming_transfers: Decimal
    reserved_transfers: Decimal
    suggested_quantity: Decimal


def _decimal(value) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def _get_purchase_order(
    db: Session, purchase_order_id: UUID, *, for_update: bool = False
) -> PurchaseOrder:
    statement = select(PurchaseOrder).where(PurchaseOrder.id == purchase_order_id)
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    order = db.scalar(statement)
    if order is None:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return order


def get_purchase_order(db: Session, purchase_order_id: UUID) -> PurchaseOrder:
    return _get_purchase_order(db, purchase_order_id)


def _order_items(db: Session, purchase_order_id: UUID) -> list[PurchaseOrderItem]:
    return list(
        db.scalars(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.purchase_order_id == purchase_order_id)
            .order_by(PurchaseOrderItem.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )


def _select_order_item(
    db: Session, purchase_order_id: UUID, item_id: UUID | None
) -> PurchaseOrderItem:
    if item_id is not None:
        item = db.scalar(
            select(PurchaseOrderItem)
            .where(
                PurchaseOrderItem.id == item_id,
                PurchaseOrderItem.purchase_order_id == purchase_order_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if item is None:
            raise HTTPException(status_code=404, detail="Purchase order item not found")
        return item
    items = _order_items(db, purchase_order_id)
    if not items:
        raise HTTPException(status_code=409, detail="Purchase order has no items")
    if len(items) > 1:
        raise HTTPException(
            status_code=422,
            detail="item_id is required for a purchase order with multiple items",
        )
    return items[0]


def _usable_forecast(
    db: Session, facility_id: UUID, medicine_id: UUID, today: date
) -> tuple[ForecastRun, list]:
    runs = list(
        db.scalars(
            select(ForecastRun)
            .where(
                ForecastRun.facility_id == facility_id,
                ForecastRun.medicine_id == medicine_id,
                ForecastRun.status == ForecastRunStatus.COMPLETED,
            )
            .order_by(ForecastRun.generated_at.desc(), ForecastRun.forecast_start_date.desc())
        ).all()
    )
    if not runs:
        raise HTTPException(
            status_code=422,
            detail="No completed forecast is available. Generate a forecast first.",
        )
    last_detail = None
    for run in runs:
        try:
            points = usable_forecast_points(db, run, today)
        except HTTPException as exc:
            last_detail = exc.detail
            continue
        return run, points
    raise HTTPException(
        status_code=422,
        detail=(
            "No usable forecast is available: "
            f"{last_detail or 'the latest completed forecast is stale or has no future points'}"
        ),
    )


def _active_facility_and_medicine(
    db: Session, facility_id: UUID, medicine_id: UUID
) -> tuple[Facility, Medicine]:
    facility = db.scalar(
        select(Facility).where(Facility.id == facility_id, Facility.is_active.is_(True))
    )
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found")
    medicine = db.scalar(
        select(Medicine).where(Medicine.id == medicine_id, Medicine.is_active.is_(True))
    )
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found")
    return facility, medicine


def suggest_order_quantity(
    db: Session, facility_id: UUID, medicine_id: UUID, today: date | None = None
) -> OrderSuggestion:
    today = today or date.today()
    _active_facility_and_medicine(db, facility_id, medicine_id)
    policy = db.scalar(
        select(FacilityMedicinePolicy).where(
            FacilityMedicinePolicy.facility_id == facility_id,
            FacilityMedicinePolicy.medicine_id == medicine_id,
        )
    )
    if policy is None:
        raise HTTPException(
            status_code=422, detail="Facility medicine policy is not configured"
        )

    run, points = _usable_forecast(db, facility_id, medicine_id, today)
    lead_time_days = int(policy.lead_time_days)
    planning_horizon_days = lead_time_days + REVIEW_PERIOD_DAYS
    forecast_days_available = len(points)
    forecast_days_used = min(forecast_days_available, planning_horizon_days)
    if forecast_days_available < planning_horizon_days:
        average_daily_demand = sum(
            (_decimal(point.predicted_demand) for point in points), Decimal("0")
        ) / Decimal(forecast_days_available)
        forecast_demand = average_daily_demand * Decimal(planning_horizon_days)
        used_average_daily_demand = True
    else:
        selected = points[:planning_horizon_days]
        forecast_demand = sum(
            (_decimal(point.predicted_demand) for point in selected), Decimal("0")
        )
        average_daily_demand = forecast_demand / Decimal(planning_horizon_days)
        used_average_daily_demand = False
    forecast_demand_raw = forecast_demand
    forecast_demand = forecast_demand.quantize(FOUR_PLACES)
    average_daily_demand = average_daily_demand.quantize(FOUR_PLACES)

    balance = db.scalar(
        select(InventoryBalance).where(
            InventoryBalance.facility_id == facility_id,
            InventoryBalance.medicine_id == medicine_id,
        )
    )
    on_hand = _decimal(balance.quantity_on_hand) if balance else Decimal("0")

    open_order_remaining = _decimal(
        db.scalar(
            select(
                func.coalesce(
                    func.sum(
                        PurchaseOrderItem.quantity_ordered
                        - PurchaseOrderItem.quantity_received
                    ),
                    0,
                )
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
            .where(
                PurchaseOrder.facility_id == facility_id,
                PurchaseOrderItem.medicine_id == medicine_id,
                PurchaseOrder.status.in_(OPEN_ORDER_STATUSES),
                PurchaseOrderItem.quantity_ordered > PurchaseOrderItem.quantity_received,
            )
        )
    )

    incoming_transfers = _decimal(
        db.scalar(
            select(func.coalesce(func.sum(RedistributionTransfer.quantity), 0)).where(
                RedistributionTransfer.destination_facility_id == facility_id,
                RedistributionTransfer.medicine_id == medicine_id,
                RedistributionTransfer.status.in_(
                    (
                        RedistributionTransferStatus.APPROVED,
                        RedistributionTransferStatus.IN_TRANSIT,
                    )
                ),
            )
        )
    )
    reserved_transfers = _decimal(
        db.scalar(
            select(func.coalesce(func.sum(RedistributionTransfer.quantity), 0)).where(
                RedistributionTransfer.source_facility_id == facility_id,
                RedistributionTransfer.medicine_id == medicine_id,
                RedistributionTransfer.status == RedistributionTransferStatus.APPROVED,
            )
        )
    )

    safety_stock = _decimal(policy.safety_stock)
    raw = (
        forecast_demand_raw
        + safety_stock
        - on_hand
        - open_order_remaining
        - incoming_transfers
        + reserved_transfers
    )
    clamped = max(raw, Decimal("0"))
    suggested_quantity = clamped.to_integral_value(rounding=ROUND_CEILING)

    return OrderSuggestion(
        facility_id=facility_id,
        medicine_id=medicine_id,
        review_period_days=REVIEW_PERIOD_DAYS,
        lead_time_days=lead_time_days,
        planning_horizon_days=planning_horizon_days,
        forecast_run_id=run.id,
        forecast_days_available=forecast_days_available,
        forecast_days_used=forecast_days_used,
        used_average_daily_demand=used_average_daily_demand,
        average_daily_demand=average_daily_demand,
        forecast_demand=forecast_demand,
        demand_over_planning_period=forecast_demand,
        safety_stock=safety_stock,
        inventory_on_hand=on_hand,
        on_hand=on_hand,
        open_order_remaining=open_order_remaining,
        incoming_transfers=incoming_transfers,
        reserved_transfers=reserved_transfers,
        suggested_quantity=suggested_quantity,
    )


def create_purchase_order(
    db: Session, payload: PurchaseOrderCreate, current_user: User, today: date | None = None
) -> PurchaseOrder:
    today = today or date.today()
    _active_facility_and_medicine(db, payload.facility_id, payload.medicine_id)
    supplier = (payload.supplier_name or "").strip()
    if not supplier:
        raise HTTPException(status_code=422, detail="Supplier is required")
    quantity = _decimal(payload.quantity)
    if quantity <= 0:
        raise HTTPException(status_code=422, detail="Order quantity must be greater than zero")

    expected_date = payload.expected_delivery_date
    if expected_date is None:
        policy = db.scalar(
            select(FacilityMedicinePolicy).where(
                FacilityMedicinePolicy.facility_id == payload.facility_id,
                FacilityMedicinePolicy.medicine_id == payload.medicine_id,
            )
        )
        if policy is None:
            raise HTTPException(
                status_code=422, detail="Facility medicine policy is not configured"
            )
        expected_date = today + timedelta(days=policy.lead_time_days)
    if expected_date < today:
        raise HTTPException(
            status_code=422, detail="Expected delivery date cannot be before today"
        )

    reference = (payload.reference_number or "").strip()
    if not reference:
        reference = f"PO-{today.strftime('%Y%m%d')}-{uuid4().hex[:8].upper()}"
    if db.scalar(
        select(PurchaseOrder.id).where(PurchaseOrder.reference_number == reference)
    ):
        raise HTTPException(
            status_code=409, detail="Purchase order reference number already exists"
        )

    try:
        order = PurchaseOrder(
            facility_id=payload.facility_id,
            supplier_name=supplier,
            expected_delivery_date=expected_date,
            status=PurchaseOrderStatus.CONFIRMED,
            reference_number=reference,
            order_date=today,
            closed_at=None,
            created_by=current_user.id,
        )
        db.add(order)
        db.flush()
        item = PurchaseOrderItem(
            purchase_order_id=order.id,
            medicine_id=payload.medicine_id,
            quantity_ordered=quantity,
            quantity_received=Decimal("0"),
        )
        db.add(item)
        db.flush()
        log_audit_event(
            db=db,
            user_id=current_user.id,
            action="PURCHASE_ORDER_CREATED",
            entity_type="purchase_order",
            entity_id=order.id,
            new_state={
                "status": order.status.value,
                "reference_number": order.reference_number,
                "expected_delivery_date": order.expected_delivery_date.isoformat(),
                "quantity_ordered": str(quantity),
            },
            details={
                "facility_id": str(order.facility_id),
                "medicine_id": str(payload.medicine_id),
                "supplier_name": supplier,
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Purchase order reference number already exists"
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(order)
    return order


def change_expected_delivery_date(
    db: Session,
    purchase_order_id: UUID,
    payload: ExpectedDateUpdate | date,
    current_user: User,
    today: date | None = None,
) -> PurchaseOrder:
    today = today or date.today()
    new_date = (
        payload.expected_delivery_date
        if isinstance(payload, ExpectedDateUpdate)
        else payload
    )
    if new_date is None:
        raise HTTPException(status_code=422, detail="expected_delivery_date is required")
    if new_date < today:
        raise HTTPException(
            status_code=422, detail="Expected delivery date cannot be before today"
        )
    order = _get_purchase_order(db, purchase_order_id, for_update=True)
    if order.status not in OPEN_ORDER_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=(
                "Expected delivery date can only be changed on an open purchase order; "
                f"current status is '{order.status.value}'"
            ),
        )
    previous_date = order.expected_delivery_date.isoformat()
    order.expected_delivery_date = new_date
    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="PURCHASE_ORDER_EXPECTED_DATE_CHANGED",
        entity_type="purchase_order",
        entity_id=order.id,
        previous_state={"expected_delivery_date": previous_date},
        new_state={"expected_delivery_date": new_date.isoformat()},
    )
    db.commit()
    db.refresh(order)
    return order


def receive_purchase_order(
    db: Session,
    purchase_order_id: UUID,
    payload: PurchaseOrderReceive,
    current_user: User,
    today: date | None = None,
) -> PurchaseOrder:
    today = today or date.today()
    order = _get_purchase_order(db, purchase_order_id, for_update=True)
    if (
        current_user.role.code == RoleCode.INVENTORY_OFFICER
        and current_user.facility_id != order.facility_id
    ):
        raise HTTPException(
            status_code=403,
            detail="Inventory officers may receive only purchase orders for their assigned facility",
        )

    existing = db.scalar(
        select(PurchaseOrderReceipt).where(
            PurchaseOrderReceipt.client_request_key == payload.client_request_key
        )
    )
    if existing is not None:
        if existing.purchase_order_id != order.id:
            raise HTTPException(
                status_code=409, detail="Client request key has already been used"
            )
        return order

    if order.status not in OPEN_ORDER_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot receive a purchase order with status '{order.status.value}'",
        )
    quantity = _decimal(payload.quantity)
    if quantity <= 0:
        raise HTTPException(status_code=422, detail="Receipt quantity must be greater than zero")
    received_date = payload.received_date or today
    if received_date > today:
        raise HTTPException(status_code=422, detail="Receipt date cannot be in the future")
    if order.order_date is not None and received_date < order.order_date:
        raise HTTPException(
            status_code=422, detail="Receipt date cannot be before the order date"
        )

    item = _select_order_item(db, order.id, payload.item_id)
    remaining = _decimal(item.quantity_ordered) - _decimal(item.quantity_received)
    if remaining <= 0:
        raise HTTPException(
            status_code=409, detail="Purchase order item has no remaining quantity to receive"
        )
    if quantity > remaining:
        raise HTTPException(
            status_code=409,
            detail=f"Receipt quantity {quantity} exceeds remaining quantity {remaining}",
        )

    previous_status = order.status.value
    try:
        transaction = record_inventory_transaction(
            db,
            InventoryTransactionCreate(
                facility_id=order.facility_id,
                medicine_id=item.medicine_id,
                transaction_type=InventoryTransactionType.RECEIPT,
                quantity=quantity,
                transaction_date=received_date,
                reference_number=order.reference_number,
                notes=f"Purchase order receipt {order.reference_number}",
            ),
            current_user,
            commit=False,
        )
        receipt = PurchaseOrderReceipt(
            purchase_order_id=order.id,
            purchase_order_item_id=item.id,
            quantity=quantity,
            received_date=received_date,
            received_by=current_user.id,
            inventory_transaction_id=transaction.id,
            client_request_key=payload.client_request_key,
        )
        db.add(receipt)
        db.flush()
        new_received = _decimal(item.quantity_received) + quantity
        item.quantity_received = new_received
        ordered = _decimal(item.quantity_ordered)
        if new_received >= ordered:
            order.status = PurchaseOrderStatus.RECEIVED
            order.closed_at = datetime.now(timezone.utc)
        else:
            order.status = PurchaseOrderStatus.PARTIALLY_RECEIVED
        log_audit_event(
            db=db,
            user_id=current_user.id,
            action="PURCHASE_ORDER_RECEIVED",
            entity_type="purchase_order",
            entity_id=order.id,
            previous_state={"status": previous_status},
            new_state={
                "status": order.status.value,
                "quantity_received": str(new_received),
                "closed_at": order.closed_at.isoformat() if order.closed_at else None,
            },
            details={
                "receipt_id": str(receipt.id),
                "inventory_transaction_id": str(transaction.id),
                "quantity": str(quantity),
                "received_date": received_date.isoformat(),
                "client_request_key": payload.client_request_key,
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Client request key has already been used"
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(order)
    return order


def cancel_purchase_order(
    db: Session,
    purchase_order_id: UUID,
    current_user: User,
    payload: PurchaseOrderCancel | None = None,
    today: date | None = None,
) -> PurchaseOrder:
    order = _get_purchase_order(db, purchase_order_id, for_update=True)
    if order.status == PurchaseOrderStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="Purchase order is already cancelled")
    if order.status not in OPEN_ORDER_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel a purchase order with status '{order.status.value}'",
        )
    received = sum(
        (_decimal(item.quantity_received) for item in _order_items(db, order.id)),
        Decimal("0"),
    )
    if received > 0:
        raise HTTPException(
            status_code=409,
            detail="Cannot cancel a purchase order after stock has been received",
        )
    previous_status = order.status.value
    reason = payload.reason if payload is not None else None
    order.status = PurchaseOrderStatus.CANCELLED
    order.closed_at = datetime.now(timezone.utc)
    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="PURCHASE_ORDER_CANCELLED",
        entity_type="purchase_order",
        entity_id=order.id,
        previous_state={"status": previous_status},
        new_state={"status": order.status.value},
        details={"reason": reason},
    )
    db.commit()
    db.refresh(order)
    return order


def close_short_purchase_order(
    db: Session,
    purchase_order_id: UUID,
    current_user: User,
    today: date | None = None,
) -> PurchaseOrder:
    order = _get_purchase_order(db, purchase_order_id, for_update=True)
    if order.status != PurchaseOrderStatus.PARTIALLY_RECEIVED:
        raise HTTPException(
            status_code=409,
            detail=(
                "Only a partially received purchase order can be closed short; "
                f"current status is '{order.status.value}'"
            ),
        )
    items = _order_items(db, order.id)
    ordered = sum((_decimal(item.quantity_ordered) for item in items), Decimal("0"))
    received = sum((_decimal(item.quantity_received) for item in items), Decimal("0"))
    if received <= 0 or received >= ordered:
        raise HTTPException(
            status_code=409,
            detail="Purchase order does not have a partial receipt to close short",
        )
    previous_status = order.status.value
    order.status = PurchaseOrderStatus.RECEIVED
    order.closed_at = datetime.now(timezone.utc)
    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="PURCHASE_ORDER_CLOSED_SHORT",
        entity_type="purchase_order",
        entity_id=order.id,
        previous_state={"status": previous_status},
        new_state={"status": order.status.value, "closed_at": order.closed_at.isoformat()},
        details={
            "quantity_ordered": str(ordered),
            "quantity_received": str(received),
        },
    )
    db.commit()
    db.refresh(order)
    return order


def get_supplier_performance(
    db: Session, facility_id: UUID | None = None
) -> list[dict]:
    query = select(PurchaseOrder).order_by(PurchaseOrder.supplier_name, PurchaseOrder.id)
    if facility_id is not None:
        query = query.where(PurchaseOrder.facility_id == facility_id)
    orders = list(db.scalars(query).all())
    if not orders:
        return []

    order_ids = [order.id for order in orders]
    items = list(
        db.scalars(
            select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id.in_(order_ids))
        ).all()
    )
    receipts = list(
        db.scalars(
            select(PurchaseOrderReceipt).where(
                PurchaseOrderReceipt.purchase_order_id.in_(order_ids)
            )
        ).all()
    )
    items_by_order: dict[UUID, list[PurchaseOrderItem]] = {}
    for item in items:
        items_by_order.setdefault(item.purchase_order_id, []).append(item)
    final_receipt_by_order: dict[UUID, date] = {}
    for receipt in receipts:
        existing = final_receipt_by_order.get(receipt.purchase_order_id)
        if existing is None or receipt.received_date > existing:
            final_receipt_by_order[receipt.purchase_order_id] = receipt.received_date

    grouped: dict[str, list[PurchaseOrder]] = {}
    for order in orders:
        grouped.setdefault(order.supplier_name or "Unspecified", []).append(order)

    results: list[dict] = []
    for supplier_name in sorted(grouped):
        supplier_orders = grouped[supplier_name]
        closed = [
            order
            for order in supplier_orders
            if order.status == PurchaseOrderStatus.RECEIVED
        ]
        ordered_total = Decimal("0")
        received_total = Decimal("0")
        for order in closed:
            for item in items_by_order.get(order.id, []):
                ordered_total += _decimal(item.quantity_ordered)
                received_total += _decimal(item.quantity_received)

        if closed and ordered_total > 0:
            fill_rate: Decimal | str = (received_total / ordered_total).quantize(FOUR_PLACES)
        else:
            fill_rate = "n/a"

        days_to_receipt: list[int] = []
        on_time_results: list[bool] = []
        for order in closed:
            final_date = final_receipt_by_order.get(order.id)
            if final_date is None:
                continue
            order_start = order.order_date
            if order_start is None and order.created_at is not None:
                order_start = order.created_at.date()
            if order_start is not None:
                days_to_receipt.append(max(0, (final_date - order_start).days))
            on_time_results.append(final_date <= order.expected_delivery_date)

        if days_to_receipt:
            mean_days: Decimal | str = (
                Decimal(sum(days_to_receipt)) / Decimal(len(days_to_receipt))
            ).quantize(FOUR_PLACES)
        else:
            mean_days = "n/a"
        if on_time_results:
            share: Decimal | str = (
                Decimal(sum(1 for value in on_time_results if value))
                / Decimal(len(on_time_results))
            ).quantize(FOUR_PLACES)
        else:
            share = "n/a"

        results.append(
            {
                "supplier_name": supplier_name,
                "closed_order_count": len(closed),
                "ordered_quantity": ordered_total,
                "received_quantity": received_total,
                "fill_rate": fill_rate,
                "mean_days_to_final_receipt": mean_days,
                "completed_by_expected_date_share": share,
            }
        )
    return results
