"""مسارات موديول الفقرات (النظام الفصلي)."""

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
from app.features.lessons.schemas.lesson import (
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

router = APIRouter(tags=["Lessons"])


@router.get("/lesson-types", response_model=LessonTypesOut)
def lesson_types(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).list_types()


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


@router.get("/plan", response_model=list[PlanItemOut])
def class_plan(
    class_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).plan(class_id, date_from, date_to)


@router.post("/plan/reorder", response_model=list[PlanItemOut])
def reorder_plan(
    data: ReorderIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).reorder(
        data.class_id, data.date, data.ordered_ids
    )


@router.get("/plan/overview", response_model=list[OverviewItemOut])
def plan_overview(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return LessonService(db, current_user).overview(date_from, date_to)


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
