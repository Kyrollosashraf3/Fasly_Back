"""lessons routes: lessons."""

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

@router.get("/lessons", response_model=list[LessonOut])
def list_lessons(
    kind: LessonKind | None = None,
    q: str | None = None,
    is_active: bool | None = None,
    class_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).list_lessons(
        kind, q, is_active, class_id, date_from, date_to
    )

@router.post(
    "/lessons", response_model=LessonOut, status_code=status.HTTP_201_CREATED
)
def create_lesson(
    data: LessonCreate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).create_lesson(data, background)

@router.get("/lessons/{lesson_id}", response_model=LessonOut)
def get_lesson(
    lesson_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).get_lesson(lesson_id)

@router.patch("/lessons/{lesson_id}", response_model=LessonOut)
def update_lesson(
    lesson_id: int,
    data: LessonUpdate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).update_lesson(
        lesson_id, data, background
    )

@router.delete("/lessons/{lesson_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lesson(
    lesson_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    LessonService(db, current_user).delete_lesson(lesson_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
