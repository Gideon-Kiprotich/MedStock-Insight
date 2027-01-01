from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.core import (
    Batch,
    Facility,
    InventoryBalance,
    InventoryTransaction,
    InventoryTransactionType,
    Medicine,
    RoleCode,
    User,
)
from app.schemas.inventory import InventoryTransactionCreate
from app.services.audit import log_audit_event
from app.services.batches import (
    add_movement,
    locked_batches,
    receive_into_batch,
    split_fefo,
)

INCREASE_TYPES = {
    InventoryTransactionType.RECEIPT,
    InventoryTransactionType.ADJUSTMENT_IN,
    InventoryTransactionType.TRANSFER_IN,
}

DECREASE_TYPES = {
    InventoryTransactionType.CONSUMPTION,
    InventoryTransactionType.ADJUSTMENT_OUT,
    InventoryTransactionType.TRANSFER_OUT,
}


def record_inventory_transaction(
    db: Session,
    payload: InventoryTransactionCreate,
    current_user: User,
    *,
    commit: bool = True,
) -> InventoryTransaction:
    try:
        return _record_inventory_transaction(db, payload, current_user, commit=commit)
    except Exception:
        if commit:
            db.rollback()
        raise


def _record_inventory_transaction(
    db: Session,
    payload: InventoryTransactionCreate,
    current_user: User,
    *,
    commit: bool = True,
) -> InventoryTransaction:
    today = date.today()
    if payload.transaction_date > today:
        raise HTTPException(status_code=422, detail="Transaction date cannot be in the future")
    if (current_user.role.code == RoleCode.INVENTORY_OFFICER
            and current_user.facility_id != payload.facility_id):
        raise HTTPException(status_code=403, detail="Inventory officers may record only their assigned facility")
    if payload.transaction_type in {InventoryTransactionType.TRANSFER_IN, InventoryTransactionType.TRANSFER_OUT}:
        raise HTTPException(status_code=422, detail="Transfer movements must use the approved transfer workflow")
    facility = db.scalar(select(Facility).where(Facility.id == payload.facility_id, Facility.is_active.is_(True)).with_for_update().execution_options(populate_existing=True))
    medicine = db.scalar(select(Medicine).where(Medicine.id == payload.medicine_id, Medicine.is_active.is_(True)))
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found")
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found")

    balance = db.scalar(
        select(InventoryBalance)
        .where(
            InventoryBalance.facility_id == payload.facility_id,
            InventoryBalance.medicine_id == payload.medicine_id,
        )
        .with_for_update().execution_options(populate_existing=True)
    )
    if balance is None:
        balance = InventoryBalance(
            facility_id=payload.facility_id,
            medicine_id=payload.medicine_id,
            quantity_on_hand=Decimal("0"),
        )
        db.add(balance)
        db.flush()

    current = Decimal(balance.quantity_on_hand)
    allocations: list[tuple[Batch, Decimal]] = []
    if payload.transaction_type in INCREASE_TYPES:
        new_quantity = current + payload.quantity
        if payload.batch_number is not None and payload.expiry_date is not None:
            batch = receive_into_batch(
                db,
                facility_id=payload.facility_id,
                medicine_id=payload.medicine_id,
                batch_number=payload.batch_number,
                expiry_date=payload.expiry_date,
                quantity=payload.quantity,
                today=today,
            )
            allocations.append((batch, payload.quantity))
    elif payload.transaction_type in DECREASE_TYPES:
        if payload.batch_id is not None:
            batch = db.scalar(
                select(Batch)
                .where(Batch.id == payload.batch_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if batch is None:
                raise HTTPException(status_code=404, detail="Batch not found")
            if (
                batch.facility_id != payload.facility_id
                or batch.medicine_id != payload.medicine_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Batch does not match the transaction facility and medicine",
                )
            if payload.quantity > Decimal(batch.quantity):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Insufficient batch quantity ({batch.quantity}) for write-off",
                )
            if payload.quantity > current:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Transaction would make inventory negative",
                )
            batch.quantity = Decimal(batch.quantity) - payload.quantity
            new_quantity = current - payload.quantity
            allocations.append((batch, -payload.quantity))
        else:
            batches = locked_batches(
                db, payload.facility_id, payload.medicine_id, for_update=True
            )
            expired = sum(
                (
                    Decimal(batch.quantity)
                    for batch in batches
                    if batch.expiry_date < today and Decimal(batch.quantity) > 0
                ),
                Decimal("0"),
            )
            usable = current - expired
            if payload.quantity > usable or payload.quantity > current:
                if payload.quantity > current:
                    detail = "Transaction would make inventory negative"
                else:
                    detail = "Insufficient usable stock; expired batches cannot be consumed"
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=detail,
                )
            chosen, _unbatched = split_fefo(batches, payload.quantity, today)
            for batch, take in chosen:
                batch.quantity = Decimal(batch.quantity) - take
                allocations.append((batch, -take))
            new_quantity = current - payload.quantity
    else:
        raise HTTPException(status_code=400, detail="Unsupported transaction type")

    transaction = InventoryTransaction(
        facility_id=payload.facility_id,
        medicine_id=payload.medicine_id,
        transaction_type=payload.transaction_type,
        quantity=payload.quantity,
        transaction_date=payload.transaction_date or date.today(),
        reference_number=payload.reference_number,
        notes=payload.notes,
        created_by=current_user.id,
    )
    balance.quantity_on_hand = new_quantity
    db.add(transaction)
    db.flush()
    for batch, signed_quantity in allocations:
        add_movement(
            db,
            transaction_id=transaction.id,
            batch_id=batch.id,
            quantity=signed_quantity,
        )
    log_audit_event(db=db, user_id=current_user.id, action="INVENTORY_TRANSACTION_CREATED",
                    entity_type="inventory_transaction", entity_id=transaction.id, new_state={"transaction_type": transaction.transaction_type.value,
                    "quantity": str(transaction.quantity), "facility_id": str(transaction.facility_id)})
    if commit:
        db.commit()
        db.refresh(transaction)
    return transaction
