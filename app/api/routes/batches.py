from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.core import User
from app.schemas.batches import BatchResponse
from app.schemas.common import CollectionResponse, Pagination
from app.services.access import scoped_facility_id
from app.services.batches import list_batches

router = APIRouter(prefix="/batches", tags=["Batches"])


@router.get("", response_model=CollectionResponse[BatchResponse])
def list_batches_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    facility_id: UUID | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
    expired: bool | None = Query(default=None),
    expiring_within_days: int | None = Query(default=None, ge=0),
    within_days: int | None = Query(default=None, ge=0),
    days: int | None = Query(default=None, ge=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> CollectionResponse[BatchResponse]:
    facility_id = scoped_facility_id(current_user, facility_id)
    window = next(
        (value for value in (expiring_within_days, within_days, days) if value is not None),
        90,
    )
    items, total = list_batches(
        db,
        facility_id=facility_id,
        medicine_id=medicine_id,
        expired=expired,
        expiring_within_days=window,
        page=page,
        page_size=page_size,
    )
    return CollectionResponse(
        data=[BatchResponse.model_validate(item) for item in items],
        pagination=Pagination(
            page=page,
            page_size=page_size,
            total=total,
            total_pages=(total + page_size - 1) // page_size if total > 0 else 1,
        ),
    )
