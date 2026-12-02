"""User assignments (تعيينات الأشخاص) - person + role + optional class."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.user.models.user import User
from app.features.user_assignment.schemas.user_assignment import (
    UserAssignmentCreate,
    UserAssignmentResponse,
    UserAssignmentUpdate,
)
from app.features.user_assignment.services import UserAssignmentService

router = APIRouter(prefix="/user-assignments", tags=["User Assignments"])


@router.get("", response_model=list[UserAssignmentResponse])
def list_user_assignments(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return UserAssignmentService(db, current_user).get_all()


@router.post(
    "", response_model=UserAssignmentResponse, status_code=status.HTTP_201_CREATED
)
def create_user_assignment(
    data: UserAssignmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return UserAssignmentService(db, current_user).create(data)


@router.get("/{assignment_id}", response_model=UserAssignmentResponse)
def get_user_assignment(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return UserAssignmentService(db, current_user).get_by_id(assignment_id)


@router.patch("/{assignment_id}", response_model=UserAssignmentResponse)
def update_user_assignment(
    assignment_id: int,
    data: UserAssignmentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return UserAssignmentService(db, current_user).update(assignment_id, data)


@router.delete("/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user_assignment(
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    UserAssignmentService(db, current_user).delete(assignment_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
