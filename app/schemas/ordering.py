from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field, model_validator

from app.models.core import PurchaseOrderStatus
from app.schemas.common import ORMModel


class PurchaseOrderCreate(BaseModel):
    facility_id: UUID
    medicine_id: UUID
    supplier_name: str | None = Field(
        default=None,
        validation_alias=AliasChoices("supplier_name", "supplier"),
    )
    quantity: Decimal = Field(gt=Decimal("0"))
    reference_number: str | None = Field(
        default=None,
        validation_alias=AliasChoices("reference_number", "reference"),
    )
    expected_delivery_date: date | None = Field(
        default=None,
        validation_alias=AliasChoices("expected_delivery_date", "expected_date"),
    )

    @model_validator(mode="after")
    def validate_supplier(self) -> "PurchaseOrderCreate":
        supplier = (self.supplier_name or "").strip()
        if not supplier:
            raise ValueError("Supplier is required")
        self.supplier_name = supplier
        if self.reference_number is not None:
            self.reference_number = self.reference_number.strip() or None
        return self


class ExpectedDateUpdate(BaseModel):
    expected_delivery_date: date | None = Field(
        default=None,
        validation_alias=AliasChoices("expected_delivery_date", "expected_date"),
    )

    @model_validator(mode="after")
    def validate_date(self) -> "ExpectedDateUpdate":
        if self.expected_delivery_date is None:
            raise ValueError("expected_delivery_date is required")
        return self


class PurchaseOrderCancel(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class PurchaseOrderReceive(BaseModel):
    quantity: Decimal = Field(gt=Decimal("0"))
    received_date: date | None = Field(
        default=None,
        validation_alias=AliasChoices("received_date", "date"),
    )
    item_id: UUID | None = Field(
        default=None,
        validation_alias=AliasChoices("item_id", "purchase_order_item_id"),
    )
    client_request_key: str = Field(
        min_length=1,
        max_length=200,
        validation_alias=AliasChoices("client_request_key", "request_key", "idempotency_key"),
    )
    batch_number: str | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def validate_key(self) -> "PurchaseOrderReceive":
        self.client_request_key = self.client_request_key.strip()
        if not self.client_request_key:
            raise ValueError("client_request_key is required")
        if (self.batch_number is None) != (self.expiry_date is None):
            raise ValueError("batch_number and expiry_date must be provided together")
        if self.batch_number is not None:
            self.batch_number = self.batch_number.strip()
            if not self.batch_number:
                raise ValueError("batch_number must not be blank")
        return self


class PurchaseOrderItemResponse(ORMModel):
    id: UUID
    purchase_order_id: UUID
    medicine_id: UUID
    quantity_ordered: Decimal
    quantity_received: Decimal
    remaining_quantity: Decimal


class PurchaseOrderReceiptResponse(ORMModel):
    id: UUID
    purchase_order_id: UUID
    purchase_order_item_id: UUID
    quantity: Decimal
    received_date: date
    received_by: UUID
    inventory_transaction_id: UUID
    client_request_key: str
    created_at: datetime


class PurchaseOrderResponse(ORMModel):
    id: UUID
    facility_id: UUID
    supplier_name: str | None
    supplier_source_name: str | None
    supplier_source_url: str | None
    supplier_source_type: str | None
    expected_delivery_date: date
    status: PurchaseOrderStatus
    reference_number: str
    order_date: date | None
    closed_at: datetime | None
    created_by: UUID
    created_at: datetime
    overdue: bool
    items: list[PurchaseOrderItemResponse] = Field(default_factory=list)
    receipts: list[PurchaseOrderReceiptResponse] = Field(default_factory=list)


class OrderSuggestionResponse(ORMModel):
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


class SupplierPerformanceResponse(BaseModel):
    supplier_name: str
    closed_order_count: int
    ordered_quantity: Decimal
    received_quantity: Decimal
    fill_rate: Decimal | str
    mean_days_to_final_receipt: Decimal | str
    completed_by_expected_date_share: Decimal | str
