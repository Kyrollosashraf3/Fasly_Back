"""visits routes: slots."""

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

def _slot_out(service: VisitService, slot) -> dict:
    father = service._father(slot.father_assignment_id)
    return {
        "id": slot.id,
        "father_id": slot.father_assignment_id,
        "father_name": father.person.full_name,
        "date": slot.date,
        "time_from": slot.time_from,
        "time_to": slot.time_to,
    }

@router.get("/visit-slots", response_model=list[VisitSlotOut])
def list_visit_slots(
    father_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = VisitService(db, current_user)
    return [
        _slot_out(service, row)
        for row in service.list_slots(father_id, date_from, date_to)
    ]

@router.get("/visit-slots/available", response_model=list[AvailableVisitSlot])
def available_visit_slots(
    father_id: int,
    date: date,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).available_slots(father_id, date)

@router.post(
    "/visit-slots",
    response_model=VisitSlotOut,
    status_code=status.HTTP_201_CREATED,
)
def create_visit_slot(
    data: VisitSlotCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = VisitService(db, current_user)
    return _slot_out(service, service.create_slot(data))

@router.patch("/visit-slots/{slot_id}", response_model=VisitSlotOut)
def update_visit_slot(
    slot_id: int,
    data: VisitSlotUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = VisitService(db, current_user)
    return _slot_out(service, service.update_slot(slot_id, data))

@router.delete("/visit-slots/{slot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_visit_slot(
    slot_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    VisitService(db, current_user).delete_slot(slot_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
