"""inventory routes: items."""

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

@router.get("/items", response_model=list[InventoryItemOut])
def list_items(
    q: str | None = None,
    category_id: int | None = None,
    returnable: bool | None = None,
    low_stock: bool | None = None,
    available_only: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).list_items(
        q=q,
        category_id=category_id,
        returnable=returnable,
        low_stock=low_stock,
        available_only=available_only,
    )

@router.post(
    "/items",
    response_model=InventoryItemOut,
    status_code=status.HTTP_201_CREATED,
)
def create_item(
    data: InventoryItemCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).create_item(data)

@router.get("/items/{item_id}", response_model=InventoryItemOut)
def get_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).get_item(item_id)

@router.get("/items/{item_id}/history")
def get_item_history(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).item_history(item_id)

@router.patch("/items/{item_id}", response_model=InventoryItemOut)
def update_item(
    item_id: int,
    data: InventoryItemUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).update_item(item_id, data)

@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    InventoryService(db, current_user).delete_item(item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.post("/stock-in", response_model=list[InventoryMovementOut])
def stock_in(
    data: InventoryStockIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).stock_in(data)

@router.post("/items/{item_id}/adjust", response_model=InventoryMovementOut)
def adjust_item(
    item_id: int,
    data: InventoryAdjust,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).adjust_item(item_id, data)

@router.post("/items/{item_id}/write-off", response_model=InventoryMovementOut)
def write_off_item(
    item_id: int,
    data: InventoryWriteOff,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).write_off_item(item_id, data)
