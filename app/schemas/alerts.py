from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.core import AlertSeverity, AlertStatus, AlertType
from app.schemas.common import ORMModel


class AlertReason(BaseModel):
    code: str
    message: str


class AlertResponse(ORMModel):
    id: UUID
    alert_type: AlertType
    severity: AlertSeverity
    status: AlertStatus
    facility_id: UUID
    facility_name: str
    medicine_id: UUID | None = None
    medicine_name: str | None = None
    batch_id: UUID | None = None
    batch_number: str | None = None
    expiry_date: date | None = None
    purchase_order_id: UUID | None = None
    purchase_order_reference: str | None = None
    subject_key: str
    reasons: list[AlertReason]
    acknowledged_by: UUID | None = None
    acknowledged_by_name: str | None = None
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AlertOpenCountResponse(BaseModel):
    count: int = Field(ge=0)


class AlertAcknowledgeAllResponse(BaseModel):
    acknowledged_count: int = Field(ge=0)
