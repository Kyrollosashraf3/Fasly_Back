"""Face recognition HTTP routes.

  GET    /face/class/{class_id}                class boys + face status
  POST   /face/class/{class_id}/match          match one captured face -> boy
  POST   /face/persons/{person_id}             register / replace a face
  POST   /face/persons/{person_id}/register-from-latest-photo
                                               register / refresh from the newest photo
  DELETE /face/persons/{person_id}             remove a registered face
"""

from fastapi import APIRouter, Depends, File, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.face.schemas import (
    FaceMatchOut,
    FaceRegisterFromPhotosOut,
    FaceStatusOut,
)
from app.features.face.services import FaceService
from app.features.user.models.user import User

router = APIRouter(prefix="/face", tags=["Face"])


@router.get("/class/{class_id}", response_model=list[FaceStatusOut])
def class_face_status(
    class_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return FaceService(db, current_user).class_status(class_id)


@router.post("/class/{class_id}/match", response_model=FaceMatchOut)
async def match_class_face(
    class_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = await file.read()
    return FaceService(db, current_user).match(class_id, data)


@router.post(
    "/class/{class_id}/register-from-photos",
    response_model=FaceRegisterFromPhotosOut,
)
def register_class_faces_from_photos(
    class_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return FaceService(db, current_user).register_from_photos(class_id)


@router.post("/persons/{person_id}", response_model=FaceStatusOut)
async def register_person_face(
    person_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = await file.read()
    return FaceService(db, current_user).register(person_id, data)


@router.post(
    "/persons/{person_id}/register-from-latest-photo",
    response_model=FaceStatusOut,
)
def register_person_face_from_latest_photo(
    person_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return FaceService(db, current_user).register_from_latest_photo(person_id)


@router.delete("/persons/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person_face(
    person_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    FaceService(db, current_user).remove(person_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
