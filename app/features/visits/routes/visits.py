"""visits routes: visits."""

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

@router.get("/visits", response_model=list[dict])
def list_visits(
    person_id: int | None = None,
    father_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).list_visits(
        person_id, father_id, date_from, date_to
    )

@router.post(
    "/visits",
    response_model=VisitOutWithNote,
    status_code=status.HTTP_201_CREATED,
)
def create_visit(
    data: VisitCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).create_visit(data)

@router.patch("/visits/{visit_id}", response_model=VisitOutWithNote)
def update_visit(
    visit_id: int,
    data: VisitUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).update_visit(visit_id, data)

@router.delete("/visits/{visit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_visit(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    VisitService(db, current_user).delete_visit(visit_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.get("/visits/overview", response_model=list[OverviewItemOut])
def visit_overview(
    status_filter: str | None = Query(None, alias="status"),
    class_id: int | None = None,
    days: int = Query(60, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if status_filter not in (None, "never", "overdue", "regular"):
        raise HTTPException(
            status_code=422, detail="status يجب أن يكون never أو overdue أو regular."
        )
    return VisitService(db, current_user).overview(status_filter, class_id, days)
