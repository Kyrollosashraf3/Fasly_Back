"""visits routes: requests."""

from datetime import date
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    HTTPException,
    Query,
    Response,
    status,
)
from sqlalchemy.orm import Session
from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.user.models.user import User
from app.features.visits.schemas import (
    AvailableVisitSlot,
    OverviewItemOut,
    VisitCreate,
    VisitFatherOut,
    VisitOutWithNote,
    VisitRequestApprove,
    VisitRequestCreate,
    VisitRequestOut,
    VisitRequestReject,
    VisitSlotCreate,
    VisitSlotOut,
    VisitSlotUpdate,
    VisitUpdate,
)
from app.features.visits.services import VisitService
from app.models.enums import VisitReqStatus

from fastapi import APIRouter

router = APIRouter(tags=['Visits'])

@router.get("/visit-requests", response_model=list[VisitRequestOut])
def list_visit_requests(
    status_filter: VisitReqStatus | None = Query(None, alias="status"),
    father_id: int | None = None,
    person_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    mine: bool | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).list_requests(
        status_filter, father_id, person_id, date_from, date_to, mine
    )

@router.post(
    "/visit-requests",
    response_model=VisitRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def create_visit_request(
    data: VisitRequestCreate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).create_request(data, background)

@router.get("/visit-requests/{request_id}", response_model=VisitRequestOut)
def get_visit_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).get_request(request_id)

@router.post("/visit-requests/{request_id}/approve", response_model=VisitRequestOut)
def approve_visit_request(
    request_id: int,
    background: BackgroundTasks,
    data: VisitRequestApprove | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).approve_request(
        request_id, data or VisitRequestApprove(), background
    )

@router.post("/visit-requests/{request_id}/reject", response_model=VisitRequestOut)
def reject_visit_request(
    request_id: int,
    background: BackgroundTasks,
    data: VisitRequestReject | None = Body(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).reject_request(
        request_id, data or VisitRequestReject(), background
    )

@router.post("/visit-requests/{request_id}/cancel", response_model=VisitRequestOut)
def cancel_visit_request(
    request_id: int,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).cancel_request(request_id, background)
