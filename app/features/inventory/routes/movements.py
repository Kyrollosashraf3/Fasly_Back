"""inventory routes: movements."""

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

@router.get("/movements", response_model=list[InventoryMovementOut])
def list_movements(
    item_id: int | None = None,
    type_filter: InvMovementType | None = Query(None, alias="type"),
    person_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).list_movements(
        item_id=item_id,
        movement_type=type_filter,
        person_id=person_id,
        date_from=date_from,
        date_to=date_to,
    )
