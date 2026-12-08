"""inventory routes: reports."""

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

@router.get("/outstanding", response_model=list[InventoryOutstandingOut])
def outstanding(
    person_id: int | None = None,
    item_id: int | None = None,
    overdue: bool | None = None,
    mine: bool | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).outstanding(
        person_id=person_id,
        item_id=item_id,
        overdue=overdue,
        mine=mine,
    )

@router.get("/summary", response_model=InventorySummary)
def summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).summary()
