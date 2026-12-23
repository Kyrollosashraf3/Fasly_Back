"""References (مراجع) HTTP routes — folders only; files use /images routes."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.reference.schemas.reference import (
    FolderCreate,
    FolderUpdate,
    ReferenceFolderOut,
)
from app.features.reference.services import ReferenceService
from app.features.user.models.user import User

router = APIRouter(prefix="/reference-folders", tags=["References"])


@router.get("", response_model=list[ReferenceFolderOut])
def list_folders(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ReferenceService(db, current_user).list_folders()


@router.get("/search")
def search_folders(
    q: str = "",
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """بحث بالاسم في الفولدرات والملفات (اسم الفولدر أو الملف أو العنوان)."""
    return ReferenceService(db, current_user).search(q, limit=max(1, min(limit, 200)))


@router.post(
    "", response_model=ReferenceFolderOut, status_code=status.HTTP_201_CREATED
)
def create_folder(
    data: FolderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ReferenceService(db, current_user).create_folder(data)


@router.patch("/{folder_id}", response_model=ReferenceFolderOut)
def update_folder(
    folder_id: int,
    data: FolderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ReferenceService(db, current_user).update_folder(folder_id, data)


@router.delete("/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(
    folder_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ReferenceService(db, current_user).delete_folder(folder_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
