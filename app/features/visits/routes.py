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
from app.features.visits.schemas.visit import (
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

router = APIRouter(tags=["Visits"])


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


@router.get("/visit-fathers", response_model=list[VisitFatherOut])
def visit_fathers(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return VisitService(db, current_user).list_fathers()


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
