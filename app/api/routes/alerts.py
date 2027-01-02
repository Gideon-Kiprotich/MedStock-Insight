from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.core import AlertSeverity, AlertStatus, AlertType, User
from app.schemas.alerts import (
    AlertAcknowledgeAllResponse,
    AlertOpenCountResponse,
    AlertResponse,
)
from app.schemas.common import CollectionResponse, Pagination
from app.services.access import scoped_facility_id
from app.services.alerts import (
    acknowledge_alert,
    acknowledge_all_alerts,
    count_open_alerts,
    list_alerts,
    sync_date_alerts,
)

router = APIRouter(prefix="/alerts", tags=["Alerts"])


@router.get("", response_model=CollectionResponse[AlertResponse])
def list_alerts_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    alert_type: AlertType | None = Query(default=None, alias="type"),
    severity: AlertSeverity | None = Query(default=None),
    status_filter: AlertStatus | None = Query(default=None, alias="status"),
    facility_id: UUID | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> CollectionResponse[AlertResponse]:
    facility_id = scoped_facility_id(current_user, facility_id)
    sync_date_alerts(db)
    items, total = list_alerts(
        db,
        alert_type=alert_type,
        severity=severity,
        status_filter=status_filter,
        facility_id=facility_id,
        medicine_id=medicine_id,
        page=page,
        page_size=page_size,
    )
    return CollectionResponse(
        data=[AlertResponse.model_validate(item) for item in items],
        pagination=Pagination(
            page=page,
            page_size=page_size,
            total=total,
            total_pages=(total + page_size - 1) // page_size if total > 0 else 1,
        ),
    )


@router.get("/open-count", response_model=AlertOpenCountResponse)
def open_alert_count_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    facility_id: UUID | None = Query(default=None),
) -> AlertOpenCountResponse:
    facility_id = scoped_facility_id(current_user, facility_id)
    return AlertOpenCountResponse(count=count_open_alerts(db, facility_id=facility_id))


@router.post("/acknowledge-all", response_model=AlertAcknowledgeAllResponse)
def acknowledge_all_alerts_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    alert_type: AlertType | None = Query(default=None, alias="type"),
    severity: AlertSeverity | None = Query(default=None),
    status_filter: AlertStatus | None = Query(default=None, alias="status"),
    facility_id: UUID | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
) -> AlertAcknowledgeAllResponse:
    facility_id = scoped_facility_id(current_user, facility_id)
    sync_date_alerts(db)
    count = acknowledge_all_alerts(
        db,
        current_user,
        alert_type=alert_type,
        severity=severity,
        status_filter=status_filter,
        facility_id=facility_id,
        medicine_id=medicine_id,
    )
    return AlertAcknowledgeAllResponse(acknowledged_count=count)


@router.post("/{alert_id}/acknowledge", response_model=AlertResponse)
def acknowledge_alert_endpoint(
    alert_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AlertResponse:
    alert = acknowledge_alert(db, alert_id, current_user)
    return AlertResponse.model_validate(alert)
