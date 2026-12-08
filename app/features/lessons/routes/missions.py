"""lessons routes: missions."""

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

@router.get("/missions/mine", response_model=list[MyMissionOut])
def my_missions(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).my_missions(date_from, date_to)

@router.get("/missions", response_model=list[MissionRowOut])
def list_missions(
    assign_id: int | None = None,
    teacher_id: int | None = None,
    class_id: int | None = None,
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).list_missions(
        assign_id, teacher_id, class_id, date_from, date_to
    )
