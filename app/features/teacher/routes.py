"""Servants directory - the legacy ``/teachers`` surface the React screens use.

The data and permission decisions live in :class:`TeacherService`; import /
template / export go through the shared EDA readers and builders.
"""

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.school_class.services import ClassService
from app.features.teacher.schemas.teacher import (
    TeacherCreate,
    TeacherResponse,
    TeacherUpdate,
)
from app.features.teacher.services import TeacherService
from app.features.user.models.user import User

router = APIRouter(prefix="/teachers", tags=["Teachers"])


@router.get("", response_model=list[TeacherResponse])
def list_teachers(
    class_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return TeacherService(db, current_user).list(class_id=class_id)


@router.get("/me", response_model=TeacherResponse)
def get_my_teacher(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The logged-in servant's own record."""
    return TeacherService(db, current_user).get_self()


@router.patch("/me", response_model=TeacherResponse)
def update_my_teacher(
    data: TeacherUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A servant edits himself; phone and class stay locked."""
    return TeacherService(db, current_user).self_update(data)


@router.get("/template")
def teachers_template(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.core.EDA.templates import build_teachers_template
    from app.features.sheet.routes import writable_class_names, xlsx_response

    return xlsx_response(
        build_teachers_template(writable_class_names(db, current_user)),
        "teachers-template.xlsx",
    )


@router.post("/import")
def import_teachers(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Upload a servants sheet: per-row failures do not stop the rest."""
    from app.core.EDA.importer import read_upload
    from app.core.EDA.read_excel import read_teachers_workbook

    classes = ClassService(db, current_user).label_lookup()
    data = read_upload(file)
    try:
        items, parse_errors = read_teachers_workbook(data, classes=classes)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    result = TeacherService(db, current_user).add_list(items)
    created = [
        {"id": teacher.id, "teacher_name": teacher.teacher_name}
        for teacher in result["created"]
    ]
    failed = parse_errors + result["failed"]
    return {
        "total_rows": len(items) + len(parse_errors),
        "created_count": len(created),
        "failed_count": len(failed),
        "created": created,
        "failed": failed,
    }


@router.get("/export")
def export_teachers(
    class_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.core.EDA.templates import build_teachers_export
    from app.features.sheet.routes import label_for, xlsx_response

    teachers = TeacherService(db, current_user).list(class_id=class_id)
    return xlsx_response(
        build_teachers_export(teachers, label_for(db, current_user)),
        "teachers.xlsx",
    )


@router.post("", response_model=TeacherResponse, status_code=status.HTTP_201_CREATED)
def create_teacher(
    data: TeacherCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return TeacherService(db, current_user).create(data)


@router.get("/{teacher_id}", response_model=TeacherResponse)
def get_teacher(
    teacher_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return TeacherService(db, current_user).get(teacher_id)


@router.patch("/{teacher_id}", response_model=TeacherResponse)
def update_teacher(
    teacher_id: int,
    data: TeacherUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return TeacherService(db, current_user).update(teacher_id, data)


@router.delete("/{teacher_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_teacher(
    teacher_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    TeacherService(db, current_user).delete(teacher_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
