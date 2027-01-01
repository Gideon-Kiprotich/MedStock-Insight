from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.core import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    RoleCode,
    User,
)
from app.schemas.common import CollectionResponse, Pagination
from app.schemas.ordering import (
    ExpectedDateUpdate,
    OrderSuggestionResponse,
    PurchaseOrderCancel,
    PurchaseOrderCreate,
    PurchaseOrderReceive,
    PurchaseOrderResponse,
    SupplierPerformanceResponse,
)
from app.services.access import ensure_facility_access, scoped_facility_id
from app.services.ordering import (
    OPEN_ORDER_STATUSES,
    cancel_purchase_order,
    change_expected_delivery_date,
    close_short_purchase_order,
    create_purchase_order,
    get_purchase_order,
    get_supplier_performance,
    receive_purchase_order,
    suggest_order_quantity,
)

router = APIRouter(prefix="/purchase-orders", tags=["Purchase Orders"])


def _purchase_order_response(db: Session, order: PurchaseOrder) -> PurchaseOrderResponse:
    db.expire(order, ["items", "receipts"])
    return PurchaseOrderResponse.model_validate(order)


@router.get("/suggestion", response_model=OrderSuggestionResponse)
def get_purchase_order_suggestion(
    facility_id: UUID,
    medicine_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OrderSuggestionResponse:
    facility_id = scoped_facility_id(current_user, facility_id)
    suggestion = suggest_order_quantity(db, facility_id, medicine_id)
    return OrderSuggestionResponse.model_validate(suggestion)


@router.get("/supplier-performance", response_model=CollectionResponse[SupplierPerformanceResponse])
def get_supplier_performance_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    facility_id: UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> CollectionResponse[SupplierPerformanceResponse]:
    facility_id = scoped_facility_id(current_user, facility_id)
    rows = get_supplier_performance(db, facility_id)
    total = len(rows)
    start = (page - 1) * page_size
    page_rows = rows[start : start + page_size]
    return CollectionResponse(
        data=[SupplierPerformanceResponse.model_validate(row) for row in page_rows],
        pagination=Pagination(
            page=page,
            page_size=page_size,
            total=total,
            total_pages=(total + page_size - 1) // page_size if total > 0 else 1,
        ),
    )


@router.post("", response_model=PurchaseOrderResponse, status_code=status.HTTP_201_CREATED)
def create_purchase_order_endpoint(
    payload: PurchaseOrderCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User, Depends(require_roles(RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER))
    ],
) -> PurchaseOrderResponse:
    order = create_purchase_order(db, payload, current_user)
    return _purchase_order_response(db, order)


@router.get("", response_model=CollectionResponse[PurchaseOrderResponse])
def list_purchase_orders_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    facility_id: UUID | None = Query(default=None),
    medicine_id: UUID | None = Query(default=None),
    status_filter: PurchaseOrderStatus | None = Query(default=None, alias="status"),
    supplier_name: str | None = Query(default=None),
    overdue: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> CollectionResponse[PurchaseOrderResponse]:
    facility_id = scoped_facility_id(current_user, facility_id)
    filters = []
    if facility_id is not None:
        filters.append(PurchaseOrder.facility_id == facility_id)
    if medicine_id is not None:
        filters.append(
            PurchaseOrder.items.any(PurchaseOrderItem.medicine_id == medicine_id)
        )
    if status_filter is not None:
        filters.append(PurchaseOrder.status == status_filter)
    if supplier_name:
        filters.append(PurchaseOrder.supplier_name.ilike(f"%{supplier_name}%"))
    if overdue is not None:
        overdue_condition = (
            PurchaseOrder.status.in_(OPEN_ORDER_STATUSES)
            & (PurchaseOrder.expected_delivery_date < date.today())
        )
        filters.append(overdue_condition if overdue else ~overdue_condition)

    query = (
        select(PurchaseOrder)
        .where(*filters)
        .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id)
    )
    items = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
    total = (
        db.scalar(select(func.count()).select_from(PurchaseOrder).where(*filters)) or 0
    )
    return CollectionResponse(
        data=[_purchase_order_response(db, item) for item in items],
        pagination=Pagination(
            page=page,
            page_size=page_size,
            total=total,
            total_pages=(total + page_size - 1) // page_size if total > 0 else 1,
        ),
    )


@router.get("/{purchase_order_id}", response_model=PurchaseOrderResponse)
def get_purchase_order_endpoint(
    purchase_order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> PurchaseOrderResponse:
    order = get_purchase_order(db, purchase_order_id)
    ensure_facility_access(current_user, order.facility_id, "Purchase order not found")
    return _purchase_order_response(db, order)


@router.post("/{purchase_order_id}/expected-date", response_model=PurchaseOrderResponse)
def change_expected_delivery_date_endpoint(
    purchase_order_id: UUID,
    payload: ExpectedDateUpdate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User, Depends(require_roles(RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER))
    ],
) -> PurchaseOrderResponse:
    order = change_expected_delivery_date(db, purchase_order_id, payload, current_user)
    return _purchase_order_response(db, order)


@router.post("/{purchase_order_id}/receive", response_model=PurchaseOrderResponse)
def receive_purchase_order_endpoint(
    purchase_order_id: UUID,
    payload: PurchaseOrderReceive,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User,
        Depends(
            require_roles(
                RoleCode.ADMINISTRATOR,
                RoleCode.SUPPLY_CHAIN_MANAGER,
                RoleCode.INVENTORY_OFFICER,
            )
        ),
    ],
) -> PurchaseOrderResponse:
    order = receive_purchase_order(db, purchase_order_id, payload, current_user)
    return _purchase_order_response(db, order)


@router.post("/{purchase_order_id}/cancel", response_model=PurchaseOrderResponse)
def cancel_purchase_order_endpoint(
    purchase_order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User, Depends(require_roles(RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER))
    ],
    payload: PurchaseOrderCancel | None = None,
) -> PurchaseOrderResponse:
    order = cancel_purchase_order(db, purchase_order_id, current_user, payload)
    return _purchase_order_response(db, order)


@router.post("/{purchase_order_id}/close-short", response_model=PurchaseOrderResponse)
def close_short_purchase_order_endpoint(
    purchase_order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[
        User, Depends(require_roles(RoleCode.ADMINISTRATOR, RoleCode.SUPPLY_CHAIN_MANAGER))
    ],
) -> PurchaseOrderResponse:
    order = close_short_purchase_order(db, purchase_order_id, current_user)
    return _purchase_order_response(db, order)
