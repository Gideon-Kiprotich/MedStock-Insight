import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.models.core import InventoryTransactionType
from app.schemas.common import ORMModel


class InventoryTransactionCreate(BaseModel):
    facility_id: uuid.UUID
    medicine_id: uuid.UUID
    transaction_type: InventoryTransactionType
    quantity: Decimal = Field(gt=0)
    transaction_date: date
    reference_number: str | None = None
    notes: str | None = None
    batch_id: uuid.UUID | None = None
    batch_number: str | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def validate_batch_fields(self) -> "InventoryTransactionCreate":
        if (self.batch_number is None) != (self.expiry_date is None):
            raise ValueError("batch_number and expiry_date must be provided together")
        if self.batch_number is not None:
            self.batch_number = self.batch_number.strip()
            if not self.batch_number:
                raise ValueError("batch_number must not be blank")
            if self.transaction_type != InventoryTransactionType.RECEIPT:
                raise ValueError("batch_number and expiry_date are only valid on receipts")
        if self.batch_id is not None:
            if self.transaction_type != InventoryTransactionType.ADJUSTMENT_OUT:
                raise ValueError("batch_id is only valid for write-off adjustments")
        return self


class InventoryTransactionResponse(ORMModel):
    id: uuid.UUID
    facility_id: uuid.UUID
    medicine_id: uuid.UUID
    transaction_type: InventoryTransactionType
    quantity: Decimal
    transaction_date: date
    reference_number: str | None
    notes: str | None
    created_by: uuid.UUID


class InventoryBalanceResponse(ORMModel):
    id: uuid.UUID
    facility_id: uuid.UUID
    medicine_id: uuid.UUID
    quantity_on_hand: Decimal
    expired_quantity: Decimal
    usable_quantity: Decimal
    updated_at: datetime


class InventoryQuery(BaseModel):
    facility_id: uuid.UUID | None = None
    medicine_id: uuid.UUID | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=200)
