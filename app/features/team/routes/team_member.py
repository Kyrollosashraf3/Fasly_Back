from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.auth.deps import get_current_user
from app.db.database import get_db
from app.features.team.schemas.team_member import (
    TeamMemberBulkCreate,
    TeamMemberCreate,
    TeamMemberResponse,
    TeamMemberUnassign,
    TeamMemberUpdate,
)
from app.features.team.services.team_member import TeamMemberService
from app.features.user.models.user import User

router = APIRouter(prefix="/team-members", tags=["Team Members"])


def _svc(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return TeamMemberService(db, user)


@router.get("", response_model=list[TeamMemberResponse])
def list_members(
    team_id: int | None = Query(None),
    assignment_id: int | None = Query(None),
    member_type: str | None = Query(None, description="boy | teacher"),
    svc: TeamMemberService = Depends(_svc),
):
    return svc.list(team_id, assignment_id, member_type)


@router.post("", response_model=TeamMemberResponse, status_code=status.HTTP_201_CREATED)
def add_member(data: TeamMemberCreate, svc: TeamMemberService = Depends(_svc)):
    return svc.create(data)


@router.post("/bulk", status_code=status.HTTP_201_CREATED)
def add_members(data: TeamMemberBulkCreate, svc: TeamMemberService = Depends(_svc)):
    return svc.bulk(data)


@router.post("/unassign")
def unassign_members(data: TeamMemberUnassign, svc: TeamMemberService = Depends(_svc)):
    return svc.unassign(data)


@router.get("/{row_id}", response_model=TeamMemberResponse)
def get_member(row_id: int, svc: TeamMemberService = Depends(_svc)):
    return svc.get(row_id)


@router.patch("/{row_id}", response_model=TeamMemberResponse)
def update_member(row_id: int, data: TeamMemberUpdate, svc: TeamMemberService = Depends(_svc)):
    return svc.update(row_id, data)


@router.delete("/{row_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_member(row_id: int, svc: TeamMemberService = Depends(_svc)):
    svc.delete(row_id)