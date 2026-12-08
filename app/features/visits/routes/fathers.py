"""visits routes: fathers."""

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

@router.get("/visit-fathers", response_model=list[VisitFatherOut])
def visit_fathers(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).list_fathers()
