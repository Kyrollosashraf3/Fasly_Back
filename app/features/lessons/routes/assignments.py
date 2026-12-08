"""lessons routes: assignments."""

from datetime import date
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Query,
    Response,
    status,
)
from sqlalchemy.orm import Session
from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.lessons.models.lesson import LessonKind
from app.features.lessons.schemas import (
    AssignOut,
    AssignUpdate,
    AssignmentsAddIn,
    AssignmentsAddOut,
    LessonCreate,
    LessonOut,
    LessonTypesOut,
    LessonUpdate,
    MissionOut,
    MissionRowOut,
    MissionsReplace,
    MyMissionOut,
    OverviewItemOut,
    PlanItemOut,
    ReorderIn,
)
from app.features.lessons.services import LessonService
from app.features.user.models.user import User

from fastapi import APIRouter

router = APIRouter(tags=['Lessons'])

@router.post(
    "/lessons/{lesson_id}/assignments",
    response_model=AssignmentsAddOut,
    status_code=status.HTTP_201_CREATED,
)
def add_assignments(
    lesson_id: int,
    data: AssignmentsAddIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).add_assignments(lesson_id, data.items)

@router.patch("/lesson-assigns/{assign_id}", response_model=AssignOut)
def update_assignment(
    assign_id: int,
    data: AssignUpdate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).update_assignment(
        assign_id, data, background
    )

@router.delete(
    "/lesson-assigns/{assign_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_assignment(
    assign_id: int,
    force: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    LessonService(db, current_user).delete_assignment(assign_id, force)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.put(
    "/lesson-assigns/{assign_id}/missions", response_model=list[MissionOut]
)
def replace_missions(
    assign_id: int,
    data: MissionsReplace,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).replace_missions(
        assign_id, data.teacher_ids, background
    )
