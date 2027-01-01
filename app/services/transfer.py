from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.core import (
    Batch,
    BatchMovement,
    Facility,
    FacilityMedicinePolicy,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    RedistributionRecommendation,
    RedistributionRecommendationStatus,
    RedistributionTransfer,
    RedistributionTransferStatus,
    RoleCode,
    User,
)
from app.schemas.transfers import TransferCreate
from app.services.audit import log_audit_event
from app.services.batches import (
    add_movement,
    locked_batches,
    split_fefo,
    usable_stock,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_transfer(
    db: Session,
    payload: TransferCreate,
    current_user: User,
) -> RedistributionTransfer:
    recommendation = db.scalar(
        select(RedistributionRecommendation)
        .where(RedistributionRecommendation.id == payload.recommendation_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if recommendation is None:
        raise HTTPException(status_code=404, detail="Redistribution recommendation not found")

    if recommendation.status != RedistributionRecommendationStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot create transfer for recommendation with status '{recommendation.status.value}'",
        )

    now = datetime.now(timezone.utc)
    if _ensure_utc(recommendation.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Redistribution recommendation has expired",
        )

    existing_transfer = db.scalar(
        select(RedistributionTransfer).where(
            RedistributionTransfer.recommendation_id == recommendation.id,
            RedistributionTransfer.status.in_(
                [
                    RedistributionTransferStatus.APPROVED,
                    RedistributionTransferStatus.IN_TRANSIT,
                    RedistributionTransferStatus.COMPLETED,
                ]
            ),
        )
    )
    if existing_transfer is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A transfer has already been created for this recommendation",
        )

    if payload.quantity <= Decimal("0"):
        raise HTTPException(status_code=400, detail="Transfer quantity must be greater than zero")

    if payload.quantity > recommendation.recommended_quantity:
        raise HTTPException(
            status_code=400,
            detail=f"Transfer quantity {payload.quantity} exceeds recommended quantity {recommendation.recommended_quantity}",
        )

    db.scalar(
        select(InventoryBalance)
        .where(
            InventoryBalance.facility_id == recommendation.source_facility_id,
            InventoryBalance.medicine_id == recommendation.medicine_id,
        )
        .with_for_update().execution_options(populate_existing=True)
    )
    available_stock = usable_stock(
        db,
        recommendation.source_facility_id,
        recommendation.medicine_id,
        date.today(),
    )
    if payload.quantity > available_stock:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Transfer quantity {payload.quantity} exceeds available source inventory {available_stock}",
        )

    batch: Batch | None = None
    if payload.batch_id is not None:
        batch = db.scalar(
            select(Batch)
            .where(Batch.id == payload.batch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if batch is None:
            raise HTTPException(status_code=404, detail="Batch not found")
        if batch.facility_id != recommendation.source_facility_id:
            raise HTTPException(status_code=400, detail="Batch does not belong to the source facility")
        if batch.medicine_id != recommendation.medicine_id:
            raise HTTPException(status_code=400, detail="Batch does not match the transfer medicine")
        if batch.expiry_date < date.today():
            raise HTTPException(status_code=409, detail="Expired batches cannot be transferred")
        if payload.quantity > Decimal(batch.quantity):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Transfer quantity {payload.quantity} exceeds available batch quantity {batch.quantity}",
            )

    transfer = RedistributionTransfer(
        recommendation_id=recommendation.id,
        source_facility_id=recommendation.source_facility_id,
        destination_facility_id=recommendation.destination_facility_id,
        medicine_id=recommendation.medicine_id,
        batch_id=batch.id if batch else None,
        quantity=payload.quantity,
        status=RedistributionTransferStatus.APPROVED,
        approved_by=current_user.id,
        approved_at=now,
    )
    db.add(transfer)
    db.flush()

    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="TRANSFER_CREATED",
        entity_type="redistribution_transfer",
        entity_id=transfer.id,
        new_state={"status": transfer.status.value, "quantity": str(transfer.quantity)},
        details={
            "recommendation_id": str(recommendation.id),
            "source_facility_id": str(transfer.source_facility_id),
            "destination_facility_id": str(transfer.destination_facility_id),
            "medicine_id": str(transfer.medicine_id),
            "batch_id": str(transfer.batch_id) if transfer.batch_id else None,
        },
    )

    db.commit()
    db.refresh(transfer)
    return transfer


def dispatch_transfer(
    db: Session,
    transfer_id: UUID,
    current_user: User,
) -> RedistributionTransfer:
    transfer = db.scalar(
        select(RedistributionTransfer).where(RedistributionTransfer.id == transfer_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if transfer is None:
        raise HTTPException(status_code=404, detail="Transfer not found")

    # Idempotency check: If already dispatched (IN_TRANSIT), return idempotently without duplicate inventory movement
    if transfer.status == RedistributionTransferStatus.IN_TRANSIT:
        return transfer

    if transfer.status != RedistributionTransferStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot dispatch transfer with status '{transfer.status.value}'",
        )

    recommendation = db.get(RedistributionRecommendation, transfer.recommendation_id)
    if recommendation is None or recommendation.status != RedistributionRecommendationStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Associated recommendation is no longer valid or approved",
        )

    now = datetime.now(timezone.utc)

    source_policy = db.scalar(
        select(FacilityMedicinePolicy).where(
            FacilityMedicinePolicy.facility_id == transfer.source_facility_id,
            FacilityMedicinePolicy.medicine_id == transfer.medicine_id,
        )
    )

    today = date.today()
    source_balance = db.scalar(
        select(InventoryBalance)
        .where(
            InventoryBalance.facility_id == transfer.source_facility_id,
            InventoryBalance.medicine_id == transfer.medicine_id,
        )
        .with_for_update().execution_options(populate_existing=True)
    )
    current_stock = Decimal(source_balance.quantity_on_hand) if source_balance else Decimal("0")
    source_batches = locked_batches(
        db, transfer.source_facility_id, transfer.medicine_id, for_update=True
    )
    expired_quantity = sum(
        (
            Decimal(batch.quantity)
            for batch in source_batches
            if batch.expiry_date < today and Decimal(batch.quantity) > 0
        ),
        Decimal("0"),
    )
    usable = max(current_stock - expired_quantity, Decimal("0"))
    if usable < transfer.quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Insufficient source inventory ({usable}) to dispatch {transfer.quantity}",
        )

    if source_policy and (usable - transfer.quantity < Decimal(source_policy.safety_stock)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Dispatch would breach source facility safety stock constraint",
        )

    allocations: list[tuple[Batch, Decimal]] = []
    if transfer.batch_id is not None:
        batch = next(
            (item for item in source_batches if item.id == transfer.batch_id), None
        )
        if batch is None or Decimal(batch.quantity) < transfer.quantity:
            batch_qty = Decimal(batch.quantity) if batch else Decimal("0")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient batch quantity ({batch_qty}) to dispatch {transfer.quantity}",
            )
        if batch.expiry_date < today:
            raise HTTPException(status_code=409, detail="Expired batches cannot be dispatched")
        batch.quantity = Decimal(batch.quantity) - transfer.quantity
        allocations.append((batch, transfer.quantity))
    else:
        chosen, _unbatched = split_fefo(source_batches, transfer.quantity, today)
        for batch, take in chosen:
            batch.quantity = Decimal(batch.quantity) - take
            allocations.append((batch, take))

    source_balance.quantity_on_hand = current_stock - transfer.quantity

    tx_out = InventoryTransaction(
        facility_id=transfer.source_facility_id,
        medicine_id=transfer.medicine_id,
        transaction_type=InventoryTransactionType.TRANSFER_OUT,
        quantity=transfer.quantity,
        transaction_date=today,
        reference_number=f"TRANSFER-OUT-{transfer.id}",
        notes=f"Dispatched transfer {transfer.id}",
        created_by=current_user.id,
    )
    db.add(tx_out)
    db.flush()
    for batch, take in allocations:
        add_movement(
            db,
            transaction_id=tx_out.id,
            batch_id=batch.id,
            quantity=-take,
        )

    prev_status = transfer.status.value
    transfer.status = RedistributionTransferStatus.IN_TRANSIT
    transfer.dispatched_by = current_user.id
    transfer.dispatched_at = now

    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="TRANSFER_DISPATCHED",
        entity_type="redistribution_transfer",
        entity_id=transfer.id,
        previous_state={"status": prev_status},
        new_state={"status": transfer.status.value},
        details={"dispatched_at": now.isoformat()},
    )

    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="INVENTORY_TRANSFER_OUT",
        entity_type="inventory_transaction",
        entity_id=tx_out.id,
        new_state={
            "facility_id": str(transfer.source_facility_id),
            "medicine_id": str(transfer.medicine_id),
            "quantity": str(transfer.quantity),
            "transaction_type": InventoryTransactionType.TRANSFER_OUT.value,
        },
        details={"transfer_id": str(transfer.id)},
    )

    db.commit()
    db.refresh(transfer)
    return transfer


def complete_transfer(
    db: Session,
    transfer_id: UUID,
    current_user: User,
) -> RedistributionTransfer:
    transfer = db.scalar(
        select(RedistributionTransfer).where(RedistributionTransfer.id == transfer_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if transfer is None:
        raise HTTPException(status_code=404, detail="Transfer not found")

    if (current_user.role.code == RoleCode.INVENTORY_OFFICER
            and current_user.facility_id != transfer.destination_facility_id):
        raise HTTPException(status_code=403, detail="Only the receiving facility officer may complete this transfer")

    # Idempotency check: If already COMPLETED, return idempotently without duplicate inventory movement
    if transfer.status == RedistributionTransferStatus.COMPLETED:
        return transfer

    if transfer.status != RedistributionTransferStatus.IN_TRANSIT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot complete transfer with status '{transfer.status.value}'",
        )

    now = datetime.now(timezone.utc)

    db.scalar(select(Facility).where(Facility.id == transfer.destination_facility_id).with_for_update())

    manifest: list[tuple[str, date, Decimal]] = []
    out_tx = db.scalar(
        select(InventoryTransaction).where(
            InventoryTransaction.transaction_type == InventoryTransactionType.TRANSFER_OUT,
            InventoryTransaction.reference_number == f"TRANSFER-OUT-{transfer.id}",
        )
    )
    if out_tx is not None:
        movements = db.scalars(
            select(BatchMovement)
            .where(BatchMovement.transaction_id == out_tx.id)
            .order_by(BatchMovement.created_at, BatchMovement.id)
        ).all()
        for movement in movements:
            amount = -Decimal(movement.quantity)
            if amount <= 0:
                continue
            source_batch = db.get(Batch, movement.batch_id)
            if source_batch is not None:
                manifest.append(
                    (source_batch.batch_number, source_batch.expiry_date, amount)
                )
    if not manifest and transfer.batch_id is not None:
        source_batch = db.get(Batch, transfer.batch_id)
        if source_batch is not None:
            manifest.append(
                (source_batch.batch_number, source_batch.expiry_date, transfer.quantity)
            )

    # Validate every destination batch before mutating balances, batches, or the ledger.
    resolved: list[tuple[Batch | None, str, date, Decimal]] = []
    for batch_number, expiry_date, amount in manifest:
        dest_batch = db.scalar(
            select(Batch)
            .where(
                Batch.facility_id == transfer.destination_facility_id,
                Batch.medicine_id == transfer.medicine_id,
                Batch.batch_number == batch_number,
            )
            .with_for_update().execution_options(populate_existing=True)
        )
        if dest_batch is not None and dest_batch.expiry_date != expiry_date:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Destination batch number already exists with a different expiry date",
            )
        resolved.append((dest_batch, batch_number, expiry_date, amount))

    dest_balance = db.scalar(
        select(InventoryBalance)
        .where(
            InventoryBalance.facility_id == transfer.destination_facility_id,
            InventoryBalance.medicine_id == transfer.medicine_id,
        )
        .with_for_update().execution_options(populate_existing=True)
    )
    if dest_balance is None:
        dest_balance = InventoryBalance(
            facility_id=transfer.destination_facility_id,
            medicine_id=transfer.medicine_id,
            quantity_on_hand=Decimal("0.00"),
        )
        db.add(dest_balance)
        db.flush()

    dest_balance.quantity_on_hand = Decimal(dest_balance.quantity_on_hand) + transfer.quantity

    tx_in = InventoryTransaction(
        facility_id=transfer.destination_facility_id,
        medicine_id=transfer.medicine_id,
        transaction_type=InventoryTransactionType.TRANSFER_IN,
        quantity=transfer.quantity,
        transaction_date=date.today(),
        reference_number=f"TRANSFER-IN-{transfer.id}",
        notes=f"Received transfer {transfer.id}",
        created_by=current_user.id,
    )
    db.add(tx_in)
    db.flush()
    for dest_batch, batch_number, expiry_date, amount in resolved:
        if dest_batch is None:
            dest_batch = Batch(
                facility_id=transfer.destination_facility_id,
                medicine_id=transfer.medicine_id,
                batch_number=batch_number,
                expiry_date=expiry_date,
                quantity=amount,
            )
            db.add(dest_batch)
            db.flush()
        else:
            dest_batch.quantity = Decimal(dest_batch.quantity) + amount
        add_movement(
            db,
            transaction_id=tx_in.id,
            batch_id=dest_batch.id,
            quantity=amount,
        )

    prev_status = transfer.status.value
    transfer.status = RedistributionTransferStatus.COMPLETED
    transfer.received_by = current_user.id
    transfer.received_at = now

    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="TRANSFER_COMPLETED",
        entity_type="redistribution_transfer",
        entity_id=transfer.id,
        previous_state={"status": prev_status},
        new_state={"status": transfer.status.value},
        details={"received_at": now.isoformat()},
    )

    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="INVENTORY_TRANSFER_IN",
        entity_type="inventory_transaction",
        entity_id=tx_in.id,
        new_state={
            "facility_id": str(transfer.destination_facility_id),
            "medicine_id": str(transfer.medicine_id),
            "quantity": str(transfer.quantity),
            "transaction_type": InventoryTransactionType.TRANSFER_IN.value,
        },
        details={"transfer_id": str(transfer.id)},
    )

    db.commit()
    db.refresh(transfer)
    return transfer


def cancel_transfer(
    db: Session,
    transfer_id: UUID,
    current_user: User,
    reason: str | None = None,
) -> RedistributionTransfer:
    transfer = db.scalar(
        select(RedistributionTransfer).where(RedistributionTransfer.id == transfer_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if transfer is None:
        raise HTTPException(status_code=404, detail="Transfer not found")

    if transfer.status == RedistributionTransferStatus.CANCELLED:
        return transfer

    if transfer.status == RedistributionTransferStatus.IN_TRANSIT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot cancel transfer in IN_TRANSIT status. Stock has already dispatched from the source facility.",
        )

    if transfer.status != RedistributionTransferStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel transfer with status '{transfer.status.value}'",
        )

    now = datetime.now(timezone.utc)
    prev_status = transfer.status.value
    transfer.status = RedistributionTransferStatus.CANCELLED
    transfer.cancelled_by = current_user.id
    transfer.cancelled_at = now
    transfer.cancellation_reason = reason

    log_audit_event(
        db=db,
        user_id=current_user.id,
        action="TRANSFER_CANCELLED",
        entity_type="redistribution_transfer",
        entity_id=transfer.id,
        previous_state={"status": prev_status},
        new_state={"status": transfer.status.value},
        details={"cancellation_reason": reason, "cancelled_at": now.isoformat()},
    )

    db.commit()
    db.refresh(transfer)
    return transfer


def get_transfer(db: Session, transfer_id: UUID) -> RedistributionTransfer:
    transfer = db.get(RedistributionTransfer, transfer_id)
    if transfer is None:
        raise HTTPException(status_code=404, detail="Transfer not found")
    return transfer
