"""Team members: boys and servants alike, through their user assignment."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query, joinedload

from app.core.data.base import BaseService
from app.core.data.common import (
    PARTICIPANT_ASSIGNMENT_ROLES,
    SERVANT_ASSIGNMENT_ROLES,
    commit,
    ensure_manager,
    ensure_staff,
    my_class_ids,
    resolve_assignment,
    scope_church,
    scoped_team,
)
from app.features.role.models.role import Role
from app.features.team.models.team import Team
from app.features.team.models.team_assignment import TeamAssignment
from app.features.team.schemas.team_member import (
    TeamMemberBulkCreate,
    TeamMemberCreate,
    TeamMemberUnassign,
    TeamMemberUpdate,
)
from app.features.user_assignment.models.user_assignment import UserAssignment

MEMBER_ROLES = PARTICIPANT_ASSIGNMENT_ROLES + SERVANT_ASSIGNMENT_ROLES
_TYPE_ROLES = {
    "boy": PARTICIPANT_ASSIGNMENT_ROLES,
    "teacher": SERVANT_ASSIGNMENT_ROLES,
}


class TeamMemberService(BaseService):
    """read : every staff login, inside its church/class scope
    write: managers, inside the same scope
    """

    # --------------------------------------------------------------- reads
    def query(self) -> Query:
        ensure_staff(self.user)
        query = (
            scope_church(
                self.db.query(TeamAssignment).join(
                    Team, TeamAssignment.team_id == Team.id
                ),
                Team,
                self.user,
            )
            .join(UserAssignment, TeamAssignment.assignment_id == UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(Role.name.in_(MEMBER_ROLES))
        )
        mine = my_class_ids(self.db, self.user)
        return query if mine is None else query.filter(Team.class_id.in_(mine or [-1]))

    def list(
        self,
        team_id: int | None = None,
        assignment_id: int | None = None,
        member_type: str | None = None,
    ) -> list[dict]:
        query = self.query()
        if team_id is not None:
            self._team(team_id)
            query = query.filter(TeamAssignment.team_id == team_id)
        if assignment_id is not None:
            query = query.filter(TeamAssignment.assignment_id == assignment_id)
        if member_type is not None:
            roles = _TYPE_ROLES.get(member_type)
            if roles is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="member_type must be boy or teacher.",
                )
            query = query.filter(Role.name.in_(roles))
        return self._serialize(query.order_by(TeamAssignment.id).all())

    def get(self, row_id: int) -> dict:
        return self._serialize([self._row(row_id)])[0]

    # -------------------------------------------------------------- writes
    def create(self, data: TeamMemberCreate) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id)
        assignment = self._member(data.assignment_id, team)
        if self._exists(team.id, assignment.id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="That member is already in the team.",
            )
        row = TeamAssignment(
            team_id=team.id,
            church_id=team.church_id,
            assignment_id=assignment.id,
        )
        self.db.add(row)
        commit(self.db, f"Team member add team={team.id} assignment={assignment.id}")
        return self._serialize([row])[0]

    def bulk(self, data: TeamMemberBulkCreate) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id)
        wanted = list(dict.fromkeys(data.assignment_ids))
        added = 0
        for assignment_id in wanted:
            assignment = self._member(assignment_id, team)
            if self._exists(team.id, assignment.id):
                continue
            self.db.add(
                TeamAssignment(
                    team_id=team.id,
                    church_id=team.church_id,
                    assignment_id=assignment.id,
                )
            )
            added += 1
        commit(self.db, f"Team member bulk team={team.id} added={added}")
        return {
            "team_id": team.id,
            "requested": len(wanted),
            "added": added,
            "skipped": len(wanted) - added,
        }

    def update(self, row_id: int, data: TeamMemberUpdate) -> dict:
        row = self._row(row_id)
        ensure_manager(self.user)
        team = self._team(data.team_id if data.team_id is not None else row.team_id)
        assignment = self._member(
            data.assignment_id if data.assignment_id is not None else row.assignment_id,
            team,
        )
        if (team.id, assignment.id) != (row.team_id, row.assignment_id) and self._exists(
            team.id, assignment.id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="That member is already in the team.",
            )
        row.team_id = team.id
        row.church_id = team.church_id
        row.assignment_id = assignment.id
        commit(self.db, f"Team member update id={row_id}")
        return self._serialize([row])[0]

    def unassign(self, data: TeamMemberUnassign) -> dict:
        ensure_manager(self.user)
        query = self.query().filter(
            TeamAssignment.assignment_id.in_(list(dict.fromkeys(data.assignment_ids)))
        )
        if data.team_id is not None:
            self._team(data.team_id)
            query = query.filter(TeamAssignment.team_id == data.team_id)
        rows = query.all()
        for row in rows:
            self.db.delete(row)
        commit(self.db, f"Team member unassign removed={len(rows)}")
        return {"removed": len(rows)}

    def delete(self, row_id: int) -> None:
        row = self._row(row_id)
        ensure_manager(self.user)
        self.db.delete(row)
        commit(self.db, f"Team member delete id={row_id}")

    # ------------------------------------------------------------- helpers
    def _row(self, row_id: int) -> TeamAssignment:
        row = self.query().filter(TeamAssignment.id == row_id).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Team member {row_id} not found.",
            )
        return row

    def _team(self, team_id: int) -> Team:
        scope = scoped_team(self.db, self.user, team_id)  # 404 if out of scope
        team = self.db.get(Team, scope.team_id) if scope is not None else None
        if team is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Team {team_id} not found.",
            )
        return team

    def _member(self, assignment_id: int, team: Team) -> UserAssignment:
        """An active BOY / servant assignment of the team's own church + class."""
        assignment = resolve_assignment(
            self.db,
            assignment_id,
            church_id=team.church_id,
            allowed_roles=MEMBER_ROLES,
            require_active=True,
            require_class=True,
            label="Member assignment",
        )
        if assignment.class_id != team.class_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="That assignment is not in the team's class.",
            )
        return assignment

    def _exists(self, team_id: int, assignment_id: int) -> bool:
        return (
            self.db.query(TeamAssignment.id)
            .filter(
                TeamAssignment.team_id == team_id,
                TeamAssignment.assignment_id == assignment_id,
            )
            .first()
            is not None
        )

    def _serialize(self, rows: list[TeamAssignment]) -> list[dict]:
        out = []
        for row in rows:
            a = row.assignment
            role_name = a.role.name if a.role is not None else ""
            out.append(
                {
                    "id": row.id,
                    "team_id": row.team_id,
                    "team_name": row.team.team_name,
                    "assignment_id": a.id,
                    "person_id": a.person_id,
                    "person_name": a.person.full_name,
                    "role_name": role_name,
                    "member_type": (
                        "boy" if role_name in PARTICIPANT_ASSIGNMENT_ROLES else "teacher"
                    ),
                    "class_id": a.class_id,
                    "created_at": row.created_at,
                }
            )
        return out