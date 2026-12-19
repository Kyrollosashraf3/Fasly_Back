"""Images HTTP routes.

  POST   /persons/{person_id}/images        upload photos + note (any role)
  GET    /persons/{person_id}/images        list a person's photos
  POST   /lesson-assigns/{assign_id}/images upload PDFs + note for a lesson
  GET    /lesson-assigns/{assign_id}/images list a distribution's files
  GET    /images/{image_id}/download        download the stored object
  PATCH  /images/{image_id}                 edit the note
  DELETE /images/{image_id}                 delete an image / file
"""

from urllib.parse import quote
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.image.schemas.image import ImageOut, ImageUpdate
from app.features.image.services import ImageService
from app.features.user.models.user import User

router = APIRouter(tags=["Images"])


@router.post(
    "/persons/{person_id}/images",
    response_model=list[ImageOut],
    status_code=status.HTTP_201_CREATED,
)
async def upload_person_images(
    person_id: int,
    note: str | None = Form(default=None),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Upload one or more photos for a person, with an optional note."""
    return await ImageService(db, current_user).upload_for_person(
        person_id, files, note
    )


@router.get("/persons/{person_id}/images", response_model=list[ImageOut])
def list_person_images(
    person_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ImageService(db, current_user).list_for_person(person_id)


@router.post(
    "/lesson-assigns/{assign_id}/images",
    response_model=list[ImageOut],
    status_code=status.HTTP_201_CREATED,
)
async def upload_assignment_files(
    assign_id: int,
    note: str | None = Form(default=None),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Upload PDF files for a lesson distribution (فقرة الخادم), with a note."""
    return await ImageService(db, current_user).upload_for_assignment(
        assign_id, files, note
    )


@router.get("/lesson-assigns/{assign_id}/images", response_model=list[ImageOut])
def list_assignment_files(
    assign_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ImageService(db, current_user).list_for_assignment(assign_id)


@router.post(
    "/reference-folders/{folder_id}/images",
    response_model=list[ImageOut],
    status_code=status.HTTP_201_CREATED,
)
async def upload_folder_files(
    folder_id: int,
    note: str | None = Form(default=None),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Upload files inside a «مراجع» folder (class amin / stage amin)."""
    return await ImageService(db, current_user).upload_for_folder(
        folder_id, files, note
    )


@router.get("/reference-folders/{folder_id}/images", response_model=list[ImageOut])
def list_folder_files(
    folder_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ImageService(db, current_user).list_for_folder(folder_id)


@router.get("/images/{image_id}/download")
def download_image(
    image_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    content, content_type, record = ImageService(db, current_user).download(image_id)
    safe_name = quote(record.file_name or "file")
    return Response(
        content=content,
        media_type=content_type or "application/octet-stream",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{record.file_name}"; '
                f"filename*=UTF-8''{safe_name}"
            ),
            "Cache-Control": "no-store",
        },
    )


@router.patch("/images/{image_id}", response_model=ImageOut)
def update_image(
    image_id: UUID,
    data: ImageUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return ImageService(db, current_user).update(image_id, data)


@router.delete("/images/{image_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_image(
    image_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ImageService(db, current_user).delete(image_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
