"""lessons routes: types."""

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

@router.get("/lesson-types", response_model=LessonTypesOut)
def lesson_types(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).list_types()
