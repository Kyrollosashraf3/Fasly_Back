from datetime import date

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.inventory.schemas.inventory import (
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

router = APIRouter(prefix="/inventory", tags=["Inventory"])


@router.get("/categories", response_model=list[InventoryCategoryOut])
def list_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).list_categories()


@router.post(
    "/categories",
    response_model=InventoryCategoryOut,
    status_code=status.HTTP_201_CREATED,
)
def create_category(
    data: InventoryCategoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).create_category(data)


@router.patch("/categories/{category_id}", response_model=InventoryCategoryOut)
def update_category(
    category_id: int,
    data: InventoryCategoryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return InventoryService(db, current_user).update_category(category_id, data)


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(
    category_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    InventoryService(db, current_user).delete_category(category_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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
