from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.models.core import ForecastModelCode, RefreshJobStatus
from app.schemas.common import ORMModel


class RefreshJobStartRequest(BaseModel):
    model_code: ForecastModelCode | None = None
    model: ForecastModelCode | None = None
    horizon_days: int | None = Field(default=None, ge=1, le=90)
    horizon: int | None = Field(default=None, ge=1, le=90)

    @model_validator(mode="after")
    def merge_aliases(self) -> "RefreshJobStartRequest":
        if self.model_code is None:
            self.model_code = self.model or ForecastModelCode.MOVING_AVERAGE_7D
        if self.horizon_days is None:
            self.horizon_days = self.horizon
        return self


class RefreshFailureResponse(BaseModel):
    facility_id: str | None = None
    medicine_id: str | None = None
    reason: str


class RefreshJobResponse(ORMModel):
    id: UUID
    status: RefreshJobStatus
    model: str
    horizon: int
    total: int
    succeeded: int
    failed: int
    failure_reasons: list[RefreshFailureResponse] = Field(default_factory=list)
    started_by: UUID | None
    started_at: datetime
    updated_at: datetime
    finished_at: datetime | None
