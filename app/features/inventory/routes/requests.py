"""inventory routes: requests."""

from datetime import date
from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Response, status
from sqlalchemy.orm import Session
from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.inventory.schemas import (
    InventoryAdjust,
    InventoryCategoryCreate,
    InventoryCategoryOut,
    InventoryCategoryUpdate,
    InventoryIssueCreate,
    InventoryIssueOut,
    InventoryIssueReturn,
    InventoryIssueVoid,
    InventoryItemCreate,
    InventoryItemOut,
    InventoryItemUpdate,
    InventoryMovementOut,
    InventoryOutstandingOut,
    InventoryRequestApprove,
    InventoryRequestCreate,
    InventoryRequestOut,
    InventoryRequestReject,
    InventoryStockIn,
    InventorySummary,
    InventoryWriteOff,
)
from app.features.inventory.services import InventoryService
from app.features.user.models.user import User
from app.models.enums import InvMovementType, InvRequestStatus

from fastapi import APIRouter

router = APIRouter(tags=['Inventory'])

@router.get("/requests", response_model=list[InventoryRequestOut])
def list_requests(
    status_filter: InvRequestStatus | None = Query(None, alias="status"),
    mine: bool | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).list_requests(
        request_status=status_filter,
        mine=mine,
        date_from=date_from,
        date_to=date_to,
    )

@router.post(
    "/requests",
    response_model=InventoryRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def create_request(
    data: InventoryRequestCreate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).create_request(data, background)

@router.get("/requests/{request_id}", response_model=InventoryRequestOut)
def get_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).get_request(request_id)

@router.post("/requests/{request_id}/approve", response_model=InventoryRequestOut)
def approve_request(
    request_id: int,
    background: BackgroundTasks,
    data: InventoryRequestApprove | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).approve_request(
        request_id, data, background
    )

@router.post("/requests/{request_id}/reject", response_model=InventoryRequestOut)
def reject_request(
    request_id: int,
    background: BackgroundTasks,
    data: InventoryRequestReject | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).reject_request(
        request_id, data, background
    )

@router.post("/requests/{request_id}/cancel", response_model=InventoryRequestOut)
def cancel_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).cancel_request(request_id)

@router.post("/requests/{request_id}/close", response_model=InventoryRequestOut)
def close_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).close_request(request_id)
