"""Persons (الأشخاص) - the shared boy / servant directory.

The router is deliberately thin: the service answers every scope and role
question, and the schemas decide what leaves the server.
"""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.person.schemas.person import (
    PersonCreate,
    PersonDirectoryEntry,
    PersonResponse,
    PersonUpdate,
)
from app.features.person.services import PersonService
from app.features.user.models.user import User

router = APIRouter(prefix="/persons", tags=["Persons"])


@router.get("", response_model=list[PersonResponse])
def list_persons(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PersonService(db, current_user).get_all()


@router.post("", response_model=PersonResponse, status_code=status.HTTP_201_CREATED)
def create_person(
    data: PersonCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PersonService(db, current_user).create(data)


@router.get("/directory", response_model=list[PersonDirectoryEntry])
def person_directory(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Compact person list with active roles/classes - for pickers.

    Declared before ``/{person_id}`` so the literal path wins.
    """
    return PersonService(db, current_user).directory()


@router.get("/{person_id}", response_model=PersonResponse)
def get_person(
    person_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PersonService(db, current_user).get_by_id(person_id)


@router.patch("/{person_id}", response_model=PersonResponse)
def update_person(
    person_id: int,
    data: PersonUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return PersonService(db, current_user).update(person_id, data)


@router.delete("/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(
    person_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    PersonService(db, current_user).delete(person_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
