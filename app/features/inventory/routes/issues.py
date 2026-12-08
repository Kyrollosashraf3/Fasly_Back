"""inventory routes: issues."""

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

@router.get("/issues", response_model=list[InventoryIssueOut])
def list_issues(
    person_id: int | None = None,
    request_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).list_issues(
        person_id=person_id,
        request_id=request_id,
        date_from=date_from,
        date_to=date_to,
    )

@router.post(
    "/issues",
    response_model=InventoryIssueOut,
    status_code=status.HTTP_201_CREATED,
)
def create_issue(
    data: InventoryIssueCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).create_issue(data)

@router.get("/issues/{issue_id}", response_model=InventoryIssueOut)
def get_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).get_issue(issue_id)

@router.post("/issues/{issue_id}/return", response_model=InventoryIssueOut)
def return_issue(
    issue_id: int,
    data: InventoryIssueReturn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).return_issue(issue_id, data)

@router.post("/issues/{issue_id}/void", response_model=InventoryIssueOut)
def void_issue(
    issue_id: int,
    data: InventoryIssueVoid,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).void_issue(issue_id, data)
