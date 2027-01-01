from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.core import (
    Facility,
    FacilityMedicinePolicy,
    ForecastModelCode,
    Medicine,
    RefreshJob,
    RefreshJobStatus,
)
from app.services.audit import log_audit_event
from app.services.forecasting import generate_forecast
from app.services.risk import generate_risk_assessment
from app.services.system_settings import get_forecast_default_horizon

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 90
STALE_AFTER = timedelta(minutes=10)
ALREADY_RUNNING_DETAIL = "A refresh job is already running"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _status_value(job: RefreshJob) -> str:
    status = job.status
    return status.value if isinstance(status, RefreshJobStatus) else str(status)


def _job_state(job: RefreshJob) -> dict:
    return {
        "status": _status_value(job),
        "model": job.model,
        "horizon": job.horizon,
        "total": job.total,
        "succeeded": job.succeeded,
        "failed": job.failed,
        "failure_reasons": list(job.failure_reasons or []),
    }


def _failure_reason(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return str(detail.get("message") or detail.get("reason") or detail)
        return str(detail)
    message = str(exc).strip()
    return message or exc.__class__.__name__


def eligible_pairs(db: Session) -> list[tuple[UUID, UUID]]:
    rows = db.execute(
        select(FacilityMedicinePolicy.facility_id, FacilityMedicinePolicy.medicine_id)
        .join(Facility, Facility.id == FacilityMedicinePolicy.facility_id)
        .join(Medicine, Medicine.id == FacilityMedicinePolicy.medicine_id)
        .where(Facility.is_active.is_(True), Medicine.is_active.is_(True))
        .distinct()
        .order_by(FacilityMedicinePolicy.facility_id, FacilityMedicinePolicy.medicine_id)
    ).all()
    return [(facility_id, medicine_id) for facility_id, medicine_id in rows]


def recover_stale_jobs(db: Session, now: datetime | None = None) -> int:
    now = now or _utcnow()
    running = db.scalars(
        select(RefreshJob).where(RefreshJob.status == RefreshJobStatus.RUNNING)
    ).all()
    recovered = 0
    for job in running:
        updated_at = _ensure_utc(job.updated_at or job.started_at)
        if updated_at is not None and now - updated_at < STALE_AFTER:
            continue
        job.status = RefreshJobStatus.FAILED
        reasons = list(job.failure_reasons or [])
        reasons.append(
            {
                "reason": (
                    "Refresh job stopped updating for more than 10 minutes and was marked failed."
                )
            }
        )
        job.failure_reasons = reasons
        job.updated_at = now
        job.finished_at = now
        db.flush()
        log_audit_event(
            db=db,
            user_id=job.started_by,
            action="REFRESH_JOB_FINISHED",
            entity_type="refresh_job",
            entity_id=job.id,
            new_state=_job_state(job),
            details={"reason": "stale_recovery"},
        )
        recovered += 1
    if recovered:
        db.commit()
    return recovered


def create_refresh_job(
    db: Session,
    *,
    started_by: UUID,
    model_code: ForecastModelCode | str | None = None,
    horizon_days: int | None = None,
) -> RefreshJob:
    now = _utcnow()
    recover_stale_jobs(db, now=now)

    existing = db.scalar(
        select(RefreshJob.id)
        .where(RefreshJob.status == RefreshJobStatus.RUNNING)
        .limit(1)
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail=ALREADY_RUNNING_DETAIL)

    if model_code is None:
        model = ForecastModelCode.MOVING_AVERAGE_7D
    else:
        try:
            model = (
                model_code
                if isinstance(model_code, ForecastModelCode)
                else ForecastModelCode(str(model_code))
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Unsupported forecast model") from exc

    horizon = horizon_days if horizon_days is not None else get_forecast_default_horizon(db)
    total = len(eligible_pairs(db))
    job = RefreshJob(
        status=RefreshJobStatus.RUNNING,
        model=model.value,
        horizon=horizon,
        total=total,
        succeeded=0,
        failed=0,
        failure_reasons=[],
        started_by=started_by,
        started_at=now,
        updated_at=now,
    )
    db.add(job)
    try:
        db.flush()
        log_audit_event(
            db=db,
            user_id=started_by,
            action="REFRESH_JOB_STARTED",
            entity_type="refresh_job",
            entity_id=job.id,
            new_state=_job_state(job),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=ALREADY_RUNNING_DETAIL) from exc
    db.refresh(job)
    return job


def _record_failure(
    db: Session,
    job_id: UUID,
    facility_id: UUID,
    medicine_id: UUID,
    reason: str,
) -> bool:
    now = _utcnow()
    job = db.get(RefreshJob, job_id)
    if job is None or _status_value(job) != RefreshJobStatus.RUNNING.value:
        db.rollback()
        return False
    reasons = list(job.failure_reasons or [])
    reasons.append(
        {
            "facility_id": str(facility_id),
            "medicine_id": str(medicine_id),
            "reason": reason,
        }
    )
    result = db.execute(
        update(RefreshJob)
        .where(
            RefreshJob.id == job_id,
            RefreshJob.status == RefreshJobStatus.RUNNING,
        )
        .values(
            failed=RefreshJob.failed + 1,
            failure_reasons=reasons,
            updated_at=now,
        )
    )
    if result.rowcount == 0:
        db.rollback()
        return False
    db.commit()
    return True


def run_refresh_job(job_id: UUID | str, session_factory=None) -> None:
    if not isinstance(job_id, UUID):
        job_id = UUID(str(job_id))
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal

    db: Session = session_factory()
    try:
        job = db.get(RefreshJob, job_id)
        if job is None or _status_value(job) != RefreshJobStatus.RUNNING.value:
            return

        pairs = eligible_pairs(db)
        model_code = ForecastModelCode(job.model)
        horizon = job.horizon

        for facility_id, medicine_id in pairs:
            now = _utcnow()
            heartbeat = db.execute(
                update(RefreshJob)
                .where(
                    RefreshJob.id == job_id,
                    RefreshJob.status == RefreshJobStatus.RUNNING,
                )
                .values(updated_at=now)
            )
            if heartbeat.rowcount == 0:
                db.rollback()
                return
            db.commit()

            try:
                run = generate_forecast(
                    db,
                    facility_id=facility_id,
                    medicine_id=medicine_id,
                    model_code=model_code,
                    horizon_days=horizon,
                    lookback_days=LOOKBACK_DAYS,
                    commit=False,
                )
                generate_risk_assessment(
                    db,
                    facility_id=facility_id,
                    medicine_id=medicine_id,
                    forecast_run_id=run.id,
                    commit=False,
                )
                result = db.execute(
                    update(RefreshJob)
                    .where(
                        RefreshJob.id == job_id,
                        RefreshJob.status == RefreshJobStatus.RUNNING,
                    )
                    .values(
                        succeeded=RefreshJob.succeeded + 1,
                        updated_at=_utcnow(),
                    )
                )
                if result.rowcount == 0:
                    db.rollback()
                    return
                db.commit()
            except Exception as exc:
                db.rollback()
                if isinstance(exc, HTTPException):
                    reason = _failure_reason(exc)
                else:
                    logger.exception("Refresh pair failed for %s/%s", facility_id, medicine_id)
                    reason = _failure_reason(exc)
                if not _record_failure(db, job_id, facility_id, medicine_id, reason):
                    return

        now = _utcnow()
        result = db.execute(
            update(RefreshJob)
            .where(
                RefreshJob.id == job_id,
                RefreshJob.status == RefreshJobStatus.RUNNING,
            )
            .values(
                status=RefreshJobStatus.COMPLETED,
                updated_at=now,
                finished_at=now,
            )
        )
        if result.rowcount == 0:
            db.rollback()
            return
        db.flush()
        finished = db.get(RefreshJob, job_id)
        if finished is not None:
            db.refresh(finished)
            log_audit_event(
                db=db,
                user_id=finished.started_by,
                action="REFRESH_JOB_FINISHED",
                entity_type="refresh_job",
                entity_id=finished.id,
                new_state=_job_state(finished),
            )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Refresh job %s failed unexpectedly", job_id)
        try:
            job = db.get(RefreshJob, job_id)
            if job is not None and _status_value(job) == RefreshJobStatus.RUNNING.value:
                reasons = list(job.failure_reasons or [])
                reasons.append({"reason": f"Refresh job failed: {_failure_reason(exc)}"})
                now = _utcnow()
                job.status = RefreshJobStatus.FAILED
                job.failure_reasons = reasons
                job.updated_at = now
                job.finished_at = now
                db.flush()
                log_audit_event(
                    db=db,
                    user_id=job.started_by,
                    action="REFRESH_JOB_FINISHED",
                    entity_type="refresh_job",
                    entity_id=job.id,
                    new_state=_job_state(job),
                    details={"reason": "unexpected_error"},
                )
                db.commit()
        except Exception:
            db.rollback()
            logger.exception("Could not mark refresh job %s failed", job_id)
    finally:
        db.close()


def launch_refresh_worker(job_id: UUID | str) -> threading.Thread:
    thread = threading.Thread(
        target=run_refresh_job,
        args=(job_id,),
        name=f"refresh-job-{job_id}",
        daemon=True,
    )
    thread.start()
    return thread


def get_latest_refresh_job(db: Session) -> RefreshJob | None:
    return db.scalar(
        select(RefreshJob)
        .order_by(RefreshJob.started_at.desc())
        .limit(1)
    )
