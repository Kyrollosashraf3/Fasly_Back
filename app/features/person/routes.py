"""Persons (الأشخاص) - the shared boy / servant directory.

The router is deliberately thin: the service answers every scope and role
question, and the schemas decide what leaves the server.
"""

import json

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.person.history import PersonHistoryService
from app.features.person.import_service import PersonImportService
from app.features.sheet.routes import xlsx_response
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


@router.get("/import/template")
def person_import_template(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The «الشعب» workbook: the columns, two examples and the class list."""
    return xlsx_response(PersonImportService(db, current_user).template(), "people.xlsx")


@router.post("/import")
def person_import(
    file: UploadFile = File(...),
    dry_run: bool = Query(default=True),
    default_role: str | None = Query(default=None),
    default_class_id: int | None = Query(default=None),
    decisions: str | None = Query(default=None, description="JSON: row -> person id or 'new'"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Preview (default) or apply a people sheet; nothing is written on preview."""
    parsed: dict = {}
    if decisions:
        try:
            parsed = json.loads(decisions) or {}
        except ValueError:
            parsed = {}
    return PersonImportService(db, current_user).run(
        file,
        dry_run=dry_run,
        default_role=default_role,
        default_class_id=default_class_id,
        decisions=parsed,
    )


@router.get("/{person_id}/history")
def get_person_history(
    person_id: int,
    include: str | None = Query(
        default=None,
        description="Comma list: attendance,follow_ups,checks,tasks",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Every assignment of the person (active and closed) with its records."""
    return PersonHistoryService(db, current_user).get(person_id, include)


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
