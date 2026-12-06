"""Boys directory - the legacy ``/boys`` surface the React screens use.

The data and every permission decision live in :class:`BoyService`; this
module only translates HTTP. Import / template / export share the same EDA
readers and builders the group screen already uses.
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
from app.features.boy.name_check import NameCheckService
from app.features.boy.schemas.boy import BoyCreate, BoyResponse, BoyUpdate
from app.features.boy.services import BoyService
from app.features.school_class.services import ClassService
from app.features.teacher.services import TeacherService
from app.features.user.models.user import User

router = APIRouter(prefix="/boys", tags=["Boys"])


@router.get("", response_model=list[BoyResponse])
def list_boys(
    class_id: int | None = None,
    issue_flag: bool | None = None,
    team_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BoyService(db, current_user).list(
        class_id=class_id, issue_flag=issue_flag, team_id=team_id
    )


@router.get("/duplicate-names")
def duplicate_names(
    threshold: int = 80,
    scope: str = "all",
    class_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Boys whose names look alike - the data-quality screen."""
    return NameCheckService(db, current_user).duplicates(
        threshold=threshold, scope=scope, class_id=class_id
    )


@router.get("/template")
def boys_template(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Sample workbook with the caller's own class / servant columns filled."""
    from app.core.EDA.templates import build_boys_template
    from app.features.sheet.routes import class_labels, writable_class_names, xlsx_response

    names = writable_class_names(db, current_user)
    labels = class_labels(db, current_user)
    teachers_by_class: dict[str, list[str]] = {}
    for teacher in TeacherService(db, current_user).list():
        label = labels.get(teacher.class_id)
        if label:
            teachers_by_class.setdefault(label, []).append(teacher.teacher_name)
    return xlsx_response(
        build_boys_template(names, teachers_by_class), "boys-template.xlsx"
    )


@router.post("/import")
def import_boys(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Upload a boys sheet: per-row failures do not stop the rest."""
    from app.core.EDA.importer import read_upload
    from app.core.EDA.read_excel import read_boys_workbook, teacher_lookup

    classes = ClassService(db, current_user).label_lookup()
    teachers = teacher_lookup(TeacherService(db, current_user).list())
    data = read_upload(file)
    try:
        items, parse_errors = read_boys_workbook(
            data, classes=classes, teachers=teachers
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    result = BoyService(db, current_user).add_list(items)
    created = [
        {"id": boy.id, "boy_name": boy.boy_name} for boy in result["created"]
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
def export_boys(
    class_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.core.EDA.templates import build_boys_export
    from app.features.sheet.routes import label_for, xlsx_response

    boys = BoyService(db, current_user).list(class_id=class_id)
    return xlsx_response(
        build_boys_export(boys, label_for(db, current_user)), "boys.xlsx"
    )


@router.post("", response_model=BoyResponse, status_code=status.HTTP_201_CREATED)
def create_boy(
    data: BoyCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BoyService(db, current_user).create(data)


@router.get("/{boy_id}", response_model=BoyResponse)
def get_boy(
    boy_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BoyService(db, current_user).get(boy_id)


@router.patch("/{boy_id}", response_model=BoyResponse)
def update_boy(
    boy_id: int,
    data: BoyUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BoyService(db, current_user).update(boy_id, data)


@router.delete("/{boy_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_boy(
    boy_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    BoyService(db, current_user).delete(boy_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
