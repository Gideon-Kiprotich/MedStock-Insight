"""Batch expiry, FEFO allocation, and movement bookkeeping."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.core import (
    Batch,
    BatchMovement,
    InventoryBalance,
)


def as_of_date(value: date | None = None) -> date:
    return value or date.today()


def expired_batch_quantity(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    as_of: date | None = None,
) -> Decimal:
    today = as_of_date(as_of)
    total = db.scalar(
        select(func.coalesce(func.sum(Batch.quantity), 0)).where(
            Batch.facility_id == facility_id,
            Batch.medicine_id == medicine_id,
            Batch.expiry_date < today,
        )
    )
    return Decimal(str(total or 0))


def usable_stock(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    as_of: date | None = None,
) -> Decimal:
    on_hand = db.scalar(
        select(InventoryBalance.quantity_on_hand).where(
            InventoryBalance.facility_id == facility_id,
            InventoryBalance.medicine_id == medicine_id,
        )
    )
    balance = Decimal(str(on_hand or 0))
    expired = expired_batch_quantity(db, facility_id, medicine_id, as_of)
    return max(balance - expired, Decimal("0"))


def locked_batches(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    *,
    for_update: bool = True,
) -> list[Batch]:
    statement = (
        select(Batch)
        .where(
            Batch.facility_id == facility_id,
            Batch.medicine_id == medicine_id,
        )
        .order_by(Batch.expiry_date, Batch.created_at, Batch.id)
    )
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return list(db.scalars(statement).all())


def split_fefo(
    batches: list[Batch], quantity: Decimal, today: date | None = None
) -> tuple[list[tuple[Batch, Decimal]], Decimal]:
    """Allocate quantity across unexpired batches earliest-expiry-first.

    Returns allocations and the remaining unbatched quantity. Expired batches are
    never included.
    """
    today = as_of_date(today)
    remaining = Decimal(quantity)
    allocations: list[tuple[Batch, Decimal]] = []
    ordered = sorted(
        batches,
        key=lambda batch: (batch.expiry_date, batch.created_at, str(batch.id)),
    )
    for batch in ordered:
        if remaining <= 0:
            break
        if batch.expiry_date < today:
            continue
        available = Decimal(batch.quantity)
        if available <= 0:
            continue
        take = min(available, remaining)
        allocations.append((batch, take))
        remaining -= take
    return allocations, remaining


def receive_into_batch(
    db: Session,
    *,
    facility_id: UUID,
    medicine_id: UUID,
    batch_number: str,
    expiry_date: date,
    quantity: Decimal,
    today: date | None = None,
) -> Batch:
    today = as_of_date(today)
    number = (batch_number or "").strip()
    if not number or expiry_date is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Batch number and expiry date are both required",
        )
    if expiry_date < today:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Expiry date cannot be in the past",
        )
    batch = db.scalar(
        select(Batch)
        .where(
            Batch.facility_id == facility_id,
            Batch.medicine_id == medicine_id,
            Batch.batch_number == number,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is not None and batch.expiry_date != expiry_date:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Batch number already exists with a different expiry date",
        )
    if batch is None:
        batch = Batch(
            facility_id=facility_id,
            medicine_id=medicine_id,
            batch_number=number,
            expiry_date=expiry_date,
            quantity=quantity,
        )
        db.add(batch)
        db.flush()
    else:
        batch.quantity = Decimal(batch.quantity) + quantity
    return batch


def add_movement(
    db: Session,
    *,
    transaction_id: UUID,
    batch_id: UUID,
    quantity: Decimal,
) -> BatchMovement:
    movement = BatchMovement(
        transaction_id=transaction_id,
        batch_id=batch_id,
        quantity=Decimal(quantity),
    )
    db.add(movement)
    return movement


def list_batches(
    db: Session,
    *,
    facility_id: UUID | None,
    medicine_id: UUID | None,
    expired: bool | None,
    expiring_within_days: int,
    page: int,
    page_size: int,
    today: date | None = None,
) -> tuple[list[Batch], int]:
    today = as_of_date(today)
    filters = [Batch.quantity > 0]
    if facility_id is not None:
        filters.append(Batch.facility_id == facility_id)
    if medicine_id is not None:
        filters.append(Batch.medicine_id == medicine_id)
    if expired is True:
        filters.append(Batch.expiry_date < today)
    else:
        filters.append(Batch.expiry_date >= today)
        filters.append(
            Batch.expiry_date <= today + timedelta(days=max(expiring_within_days, 0))
        )
    total = db.scalar(select(func.count()).select_from(Batch).where(*filters)) or 0
    items = list(
        db.scalars(
            select(Batch)
            .where(*filters)
            .order_by(Batch.expiry_date, Batch.batch_number, Batch.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return items, int(total)


def count_batches_by_expiry(
    db: Session,
    *,
    facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    expiring_within_days: int = 90,
    today: date | None = None,
) -> tuple[int, int]:
    """Count active batches that are expired and expiring soon."""
    today = as_of_date(today)
    base = [Batch.quantity > 0]
    if facility_id is not None:
        base.append(Batch.facility_id == facility_id)
    if medicine_id is not None:
        base.append(Batch.medicine_id == medicine_id)
    expired_count = db.scalar(
        select(func.count()).select_from(Batch).where(*base, Batch.expiry_date < today)
    ) or 0
    expiring_count = db.scalar(
        select(func.count())
        .select_from(Batch)
        .where(
            *base,
            Batch.expiry_date >= today,
            Batch.expiry_date <= today + timedelta(days=max(expiring_within_days, 0)),
        )
    ) or 0
    return int(expired_count), int(expiring_count)
