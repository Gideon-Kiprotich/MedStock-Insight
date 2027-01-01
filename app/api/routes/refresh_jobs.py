from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.db.session import get_db
from app.models.core import RoleCode, User
from app.schemas.refresh import RefreshJobResponse, RefreshJobStartRequest
from app.services.refresh import (
    create_refresh_job,
    get_latest_refresh_job,
    launch_refresh_worker,
    recover_stale_jobs,
)

router = APIRouter(prefix="/refresh-jobs", tags=["Refresh Jobs"])


@router.post("", response_model=RefreshJobResponse, status_code=status.HTTP_202_ACCEPTED)
def start_refresh_job(
    payload: RefreshJobStartRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(require_roles(RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER)),
    ],
) -> RefreshJobResponse:
    job = create_refresh_job(
        db,
        started_by=current_user.id,
        model_code=payload.model_code,
        horizon_days=payload.horizon_days,
    )
    launch_refresh_worker(job.id)
    return RefreshJobResponse.model_validate(job)


@router.get("/latest", response_model=RefreshJobResponse)
def read_latest_refresh_job(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[
        User,
        Depends(require_roles(RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER)),
    ],
) -> RefreshJobResponse:
    recover_stale_jobs(db)
    job = get_latest_refresh_job(db)
    if job is None:
        raise HTTPException(status_code=404, detail="No refresh job has been run")
    return RefreshJobResponse.model_validate(job)
