"""Operational alert persistence, synchronization, acknowledgement, and queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.core import (
    Alert,
    AlertSeverity,
    AlertStatus,
    AlertType,
    Batch,
    PurchaseOrder,
    PurchaseOrderStatus,
    RiskAssessment,
    RiskLevel,
    RoleCode,
    User,
)
from app.services.access import scoped_facility_id
from app.services.audit import log_audit_event

SEVERITY_RANK = {
    AlertSeverity.LOW: 1,
    AlertSeverity.MEDIUM: 2,
    AlertSeverity.HIGH: 3,
    AlertSeverity.CRITICAL: 4,
}

RISK_LEVEL_REASON_CODES = {
    RiskLevel.CRITICAL: "RISK_LEVEL_CRITICAL",
    RiskLevel.HIGH: "RISK_LEVEL_HIGH",
}

OPEN_ORDER_STATUSES = (
    PurchaseOrderStatus.CONFIRMED,
    PurchaseOrderStatus.PARTIALLY_RECEIVED,
)
ORDER_BY_WINDOW_DAYS = 3
EXPIRY_WINDOW_DAYS = 30


@dataclass(frozen=True)
class _DesiredAlert:
    alert_type: AlertType
    subject_key: str
    severity: AlertSeverity
    facility_id: UUID
    medicine_id: UUID | None = None
    batch_id: UUID | None = None
    purchase_order_id: UUID | None = None
    reasons: tuple[dict, ...] = ()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _severity_rank(severity: AlertSeverity | str) -> int:
    if isinstance(severity, str):
        try:
            severity = AlertSeverity(severity)
        except ValueError:
            return 0
    return SEVERITY_RANK.get(severity, 0)


def _reason(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def _unresolved_alert(
    db: Session, alert_type: AlertType, subject_key: str
) -> Alert | None:
    return db.scalar(
        select(Alert)
        .where(
            Alert.alert_type == alert_type,
            Alert.subject_key == subject_key,
            Alert.status != AlertStatus.RESOLVED,
        )
        .order_by(Alert.created_at.desc(), Alert.id.desc())
        .limit(1)
    )


def _resolve_alert(alert: Alert, now: datetime) -> None:
    alert.status = AlertStatus.RESOLVED
    alert.resolved_at = now
    alert.updated_at = now


def _apply_desired(db: Session, alert: Alert, desired: _DesiredAlert, now: datetime) -> None:
    old_severity = alert.severity
    changed = False
    if old_severity != desired.severity:
        alert.severity = desired.severity
        changed = True
    if list(alert.reasons or []) != list(desired.reasons):
        alert.reasons = list(desired.reasons)
        changed = True
    for attr in ("facility_id", "medicine_id", "batch_id", "purchase_order_id"):
        value = getattr(desired, attr)
        if getattr(alert, attr) != value:
            setattr(alert, attr, value)
            changed = True
    if (
        alert.status == AlertStatus.ACKNOWLEDGED
        and _severity_rank(desired.severity) > _severity_rank(old_severity)
    ):
        alert.status = AlertStatus.OPEN
        alert.acknowledged_by = None
        alert.acknowledged_at = None
        changed = True
    if changed:
        alert.updated_at = now
    db.flush()


def _create_alert(db: Session, desired: _DesiredAlert, now: datetime) -> tuple[Alert, bool]:
    alert = Alert(
        alert_type=desired.alert_type,
        severity=desired.severity,
        status=AlertStatus.OPEN,
        facility_id=desired.facility_id,
        medicine_id=desired.medicine_id,
        batch_id=desired.batch_id,
        purchase_order_id=desired.purchase_order_id,
        subject_key=desired.subject_key,
        reasons=list(desired.reasons),
        created_at=now,
        updated_at=now,
    )
    try:
        with db.begin_nested():
            db.add(alert)
            db.flush()
        return alert, True
    except IntegrityError:
        if alert in db:
            db.expunge(alert)
        existing = _unresolved_alert(db, desired.alert_type, desired.subject_key)
        if existing is None:
            raise
        return existing, False


def _sync_desired(db: Session, desired: _DesiredAlert, now: datetime) -> Alert:
    existing = _unresolved_alert(db, desired.alert_type, desired.subject_key)
    if existing is None:
        existing, created = _create_alert(db, desired, now)
        if created:
            return existing
    _apply_desired(db, existing, desired, now)
    return existing


def _risk_desired(
    assessment: RiskAssessment, facility_id: UUID, medicine_id: UUID, today: date
) -> _DesiredAlert | None:
    reasons: list[dict] = []
    level = assessment.risk_level
    if level == RiskLevel.CRITICAL:
        reasons.append(
            _reason(
                "RISK_LEVEL_CRITICAL",
                "Latest risk assessment is CRITICAL",
            )
        )
    elif level == RiskLevel.HIGH:
        reasons.append(
            _reason(
                "RISK_LEVEL_HIGH",
                "Latest risk assessment is HIGH",
            )
        )

    order_by_date = assessment.order_by_date
    if order_by_date is not None:
        if order_by_date < today:
            reasons.append(
                _reason(
                    "ORDER_TOO_LATE",
                    f"Order-by date {order_by_date.isoformat()} has passed",
                )
            )
        elif order_by_date <= today + timedelta(days=ORDER_BY_WINDOW_DAYS):
            reasons.append(
                _reason(
                    "ORDER_BY_WITHIN_3_DAYS",
                    f"Order-by date {order_by_date.isoformat()} is within 3 days",
                )
            )

    if not reasons:
        return None
    if level == RiskLevel.CRITICAL:
        severity = AlertSeverity.CRITICAL
    elif level == RiskLevel.HIGH:
        severity = AlertSeverity.HIGH
    else:
        severity = AlertSeverity.MEDIUM
    return _DesiredAlert(
        alert_type=AlertType.STOCKOUT_RISK,
        subject_key=f"{facility_id}:{medicine_id}",
        severity=severity,
        facility_id=facility_id,
        medicine_id=medicine_id,
        reasons=tuple(reasons),
    )


def sync_risk_alert(
    db: Session,
    facility_id: UUID,
    medicine_id: UUID,
    today: date | None = None,
) -> Alert | None:
    """Synchronize the STOCKOUT_RISK alert from the latest saved risk assessment."""
    today = today or date.today()
    now = _utcnow()
    subject_key = f"{facility_id}:{medicine_id}"
    assessment = db.scalar(
        select(RiskAssessment)
        .where(
            RiskAssessment.facility_id == facility_id,
            RiskAssessment.medicine_id == medicine_id,
        )
        .order_by(RiskAssessment.assessed_at.desc(), RiskAssessment.id.desc())
        .limit(1)
    )
    desired = (
        _risk_desired(assessment, facility_id, medicine_id, today)
        if assessment is not None
        else None
    )
    if desired is None:
        existing = _unresolved_alert(db, AlertType.STOCKOUT_RISK, subject_key)
        if existing is not None:
            _resolve_alert(existing, now)
            db.flush()
        return None
    return _sync_desired(db, desired, now)


def _date_desired_alerts(db: Session, today: date) -> dict[tuple[AlertType, str], _DesiredAlert]:
    desired: dict[tuple[AlertType, str], _DesiredAlert] = {}
    expiry_limit = today + timedelta(days=EXPIRY_WINDOW_DAYS)
    batches = db.scalars(
        select(Batch).where(Batch.quantity > 0, Batch.expiry_date <= expiry_limit)
    ).all()
    for batch in batches:
        if batch.expiry_date < today:
            severity = AlertSeverity.HIGH
            reasons = (
                _reason(
                    "BATCH_EXPIRED",
                    f"Batch {batch.batch_number} expired on {batch.expiry_date.isoformat()}",
                ),
            )
        else:
            severity = AlertSeverity.MEDIUM
            reasons = (
                _reason(
                    "BATCH_EXPIRING_SOON",
                    f"Batch {batch.batch_number} expires on {batch.expiry_date.isoformat()}",
                ),
            )
        subject_key = str(batch.id)
        desired[(AlertType.EXPIRY, subject_key)] = _DesiredAlert(
            alert_type=AlertType.EXPIRY,
            subject_key=subject_key,
            severity=severity,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            batch_id=batch.id,
            reasons=reasons,
        )

    orders = db.scalars(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(
            PurchaseOrder.status.in_(OPEN_ORDER_STATUSES),
            PurchaseOrder.expected_delivery_date < today,
        )
    ).all()
    for order in orders:
        subject_key = str(order.id)
        ordered_items = sorted(order.items, key=lambda item: str(item.id))
        desired[(AlertType.ORDER_OVERDUE, subject_key)] = _DesiredAlert(
            alert_type=AlertType.ORDER_OVERDUE,
            subject_key=subject_key,
            severity=AlertSeverity.HIGH,
            facility_id=order.facility_id,
            medicine_id=ordered_items[0].medicine_id if ordered_items else None,
            purchase_order_id=order.id,
            reasons=(
                _reason(
                    "ORDER_PAST_EXPECTED_DATE",
                    (
                        f"Purchase order {order.reference_number} was expected on "
                        f"{order.expected_delivery_date.isoformat()}"
                    ),
                ),
            ),
        )
    return desired


def sync_date_alerts(
    db: Session,
    today: date | None = None,
    *,
    commit: bool = True,
) -> dict[str, int]:
    """Idempotently synchronize EXPIRY and ORDER_OVERDUE alerts for a date."""
    today = today or date.today()
    now = _utcnow()
    desired = _date_desired_alerts(db, today)

    existing_rows = list(
        db.scalars(
            select(Alert).where(
                Alert.alert_type.in_((AlertType.EXPIRY, AlertType.ORDER_OVERDUE)),
                Alert.status != AlertStatus.RESOLVED,
            )
        ).all()
    )
    existing_map = {(row.alert_type, row.subject_key): row for row in existing_rows}

    created = 0
    updated = 0
    resolved = 0
    for key, item in desired.items():
        existing = existing_map.get(key)
        if existing is None:
            existing, was_created = _create_alert(db, item, now)
            if was_created:
                created += 1
            else:
                _apply_desired(db, existing, item, now)
                updated += 1
        else:
            _apply_desired(db, existing, item, now)
            updated += 1

    for key, existing in existing_map.items():
        if key in desired:
            continue
        if existing.status != AlertStatus.RESOLVED:
            _resolve_alert(existing, now)
            resolved += 1
    if resolved:
        db.flush()
    if commit:
        db.commit()
    return {"created": created, "updated": updated, "resolved": resolved}


def count_open_alerts(
    db: Session,
    facility_id: UUID | None = None,
    today: date | None = None,
    *,
    sync: bool = True,
) -> int:
    """Count OPEN alerts, optionally scoped to a facility."""
    if sync:
        sync_date_alerts(db, today=today, commit=True)
    filters = [Alert.status == AlertStatus.OPEN]
    if facility_id is not None:
        filters.append(Alert.facility_id == facility_id)
    return int(db.scalar(select(func.count()).select_from(Alert).where(*filters)) or 0)


def list_alerts(
    db: Session,
    *,
    alert_type: AlertType | None = None,
    severity: AlertSeverity | None = None,
    status_filter: AlertStatus | None = None,
    facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[Alert], int]:
    filters = []
    if alert_type is not None:
        filters.append(Alert.alert_type == alert_type)
    if severity is not None:
        filters.append(Alert.severity == severity)
    if status_filter is not None:
        filters.append(Alert.status == status_filter)
    if facility_id is not None:
        filters.append(Alert.facility_id == facility_id)
    if medicine_id is not None:
        filters.append(Alert.medicine_id == medicine_id)

    total = int(db.scalar(select(func.count()).select_from(Alert).where(*filters)) or 0)
    severity_order = case(
        (Alert.severity == AlertSeverity.CRITICAL, 0),
        (Alert.severity == AlertSeverity.HIGH, 1),
        (Alert.severity == AlertSeverity.MEDIUM, 2),
        (Alert.severity == AlertSeverity.LOW, 3),
        else_=4,
    )
    query = (
        select(Alert)
        .options(
            joinedload(Alert.facility),
            joinedload(Alert.medicine),
            joinedload(Alert.batch),
            joinedload(Alert.purchase_order),
            joinedload(Alert.acknowledged_by_user),
        )
        .where(*filters)
        .order_by(severity_order, Alert.created_at.desc(), Alert.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.scalars(query).unique().all())
    return items, total


def get_alert(db: Session, alert_id: UUID) -> Alert | None:
    return db.scalar(
        select(Alert)
        .options(
            joinedload(Alert.facility),
            joinedload(Alert.medicine),
            joinedload(Alert.batch),
            joinedload(Alert.purchase_order),
            joinedload(Alert.acknowledged_by_user),
        )
        .where(Alert.id == alert_id)
    )


def _ensure_alert_acknowledge_access(user: User, alert: Alert) -> None:
    if user.role.code != RoleCode.INVENTORY_OFFICER:
        return
    facility_id = scoped_facility_id(user, None)
    if alert.facility_id != facility_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inventory officers may acknowledge only alerts for their assigned facility",
        )


def acknowledge_alert(
    db: Session,
    alert_id: UUID,
    user: User,
    *,
    commit: bool = True,
) -> Alert:
    alert = get_alert(db, alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found")
    _ensure_alert_acknowledge_access(user, alert)
    if alert.status == AlertStatus.RESOLVED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resolved alerts cannot be acknowledged",
        )
    if alert.status == AlertStatus.ACKNOWLEDGED:
        return alert

    now = _utcnow()
    alert.status = AlertStatus.ACKNOWLEDGED
    alert.acknowledged_by = user.id
    alert.acknowledged_at = now
    alert.updated_at = now
    log_audit_event(
        db=db,
        user_id=user.id,
        action="ALERT_ACKNOWLEDGED",
        entity_type="alert",
        entity_id=alert.id,
        previous_state={"status": AlertStatus.OPEN.value},
        new_state={"status": AlertStatus.ACKNOWLEDGED.value},
        details={
            "alert_type": alert.alert_type.value,
            "severity": alert.severity.value,
            "facility_id": str(alert.facility_id),
        },
    )
    if commit:
        db.commit()
        db.refresh(alert)
    return alert


def acknowledge_all_alerts(
    db: Session,
    user: User,
    *,
    alert_type: AlertType | None = None,
    severity: AlertSeverity | None = None,
    status_filter: AlertStatus | None = None,
    facility_id: UUID | None = None,
    medicine_id: UUID | None = None,
    commit: bool = True,
) -> int:
    facility_id = scoped_facility_id(user, facility_id)
    filters = []
    if alert_type is not None:
        filters.append(Alert.alert_type == alert_type)
    if severity is not None:
        filters.append(Alert.severity == severity)
    if status_filter is not None:
        filters.append(Alert.status == status_filter)
    if facility_id is not None:
        filters.append(Alert.facility_id == facility_id)
    if medicine_id is not None:
        filters.append(Alert.medicine_id == medicine_id)

    alerts = list(
        db.scalars(
            select(Alert).where(*filters).order_by(Alert.created_at.desc(), Alert.id)
        ).all()
    )
    now = _utcnow()
    acknowledged = 0
    for alert in alerts:
        if alert.status != AlertStatus.OPEN:
            continue
        alert.status = AlertStatus.ACKNOWLEDGED
        alert.acknowledged_by = user.id
        alert.acknowledged_at = now
        alert.updated_at = now
        log_audit_event(
            db=db,
            user_id=user.id,
            action="ALERT_ACKNOWLEDGED",
            entity_type="alert",
            entity_id=alert.id,
            previous_state={"status": AlertStatus.OPEN.value},
            new_state={"status": AlertStatus.ACKNOWLEDGED.value},
            details={
                "alert_type": alert.alert_type.value,
                "severity": alert.severity.value,
                "facility_id": str(alert.facility_id),
            },
        )
        acknowledged += 1
    if commit:
        db.commit()
    return acknowledged
