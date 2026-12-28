from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import InstrumentedAttribute

from app.models.core import RoleCode, User


def scoped_facility_id(user: User, requested: UUID | None) -> UUID | None:
    if user.role.code != RoleCode.INVENTORY_OFFICER:
        return requested
    if user.facility_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inventory officer is not assigned to a facility",
        )
    if requested is not None and requested != user.facility_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inventory officers may view only their assigned facility",
        )
    return user.facility_id


def ensure_facility_access(
    user: User | None,
    facility_id: UUID,
    not_found_detail: str = "Record not found",
) -> None:
    if user is None or user.role.code != RoleCode.INVENTORY_OFFICER:
        return
    if user.facility_id != facility_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)


def facility_participation_filter(
    user: User,
    source_facility_column: InstrumentedAttribute,
    destination_facility_column: InstrumentedAttribute,
):
    if user.role.code != RoleCode.INVENTORY_OFFICER:
        return None
    facility_id = scoped_facility_id(user, None)
    return or_(
        source_facility_column == facility_id,
        destination_facility_column == facility_id,
    )


def ensure_facility_participation(
    user: User | None,
    source_facility_id: UUID,
    destination_facility_id: UUID,
    not_found_detail: str = "Record not found",
) -> None:
    if user is None or user.role.code != RoleCode.INVENTORY_OFFICER:
        return
    if user.facility_id not in (source_facility_id, destination_facility_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=not_found_detail)
