import uuid
from datetime import date, datetime
from decimal import Decimal

from app.schemas.common import ORMModel


class BatchResponse(ORMModel):
    id: uuid.UUID
    facility_id: uuid.UUID
    medicine_id: uuid.UUID
    batch_number: str
    expiry_date: date
    quantity: Decimal
    expired: bool
    created_at: datetime
    updated_at: datetime
