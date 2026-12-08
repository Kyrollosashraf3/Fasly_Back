"""lessons routes: Excel — نموذج التوزيعات واستيرادها."""

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.lessons.services import LessonService
from app.features.sheet.routes import xlsx_response
from app.features.user.models.user import User

router = APIRouter(tags=["Lessons"])


@router.get("/lessons/import/template")
def assignments_template(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """نموذج إكسيل فيه أعمدة التوزيعات وأمثلة ومكتبة الفقرات والفصول."""
    return xlsx_response(
        LessonService(db, current_user).assignments_template(),
        "lesson-assignments.xlsx",
    )


@router.post("/lessons/import")
def import_assignments(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """يقرا النموذج ويضيف التوزيعات؛ بيرجّع اللي اتضاف واللي اتساب والغلط."""
    return LessonService(db, current_user).import_assignments(file)
