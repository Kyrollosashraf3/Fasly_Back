"""Boys assigned to a team through their BOY user assignment."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    assignment_ids_for_boys,
    boy_ids_for_persons,
    commit,
    ensure_boy_access,
    ensure_manager,
    ensure_staff,
    get_or_404,
    my_class_ids,
    scope_church,
    scoped_team,
)
from app.features.boy.models.boy import Boy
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


class TeamMemberService(BaseService):
    """Compatibility API for boy memberships backed by team_assignments."""

    def query(self) -> Query:
        ensure_staff(self.user)
        query = (
            scope_church(self.db.query(TeamAssignment), TeamAssignment, self.user)
            .join(Team, TeamAssignment.team_id == Team.id)
            .join(UserAssignment, TeamAssignment.assignment_id == UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(Role.name == "BOY")
        )
        mine = my_class_ids(self.db, self.user)
        return query if mine is None else query.filter(Team.class_id.in_(mine))

    def list(
        self, team_id: int | None = None, boy_id: int | None = None
    ) -> list[dict]:
        query = self.query()
        if team_id is not None:
            self._team(team_id)
            query = query.filter(TeamAssignment.team_id == team_id)
        if boy_id is not None:
            ids = assignment_ids_for_boys(self.db, [boy_id])
            query = query.filter(TeamAssignment.assignment_id.in_(ids))
        return self._serialize(query.order_by(TeamAssignment.id).all())

    def get(self, row_id: int) -> dict:
        row = self._row(row_id)
        return self._serialize([row])[0]

    def create(self, data: TeamMemberCreate) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id)
        boy = self._boy(data.boy_id, team)
        assignment_id = self._assignment_id(boy, team)
        row = TeamAssignment(
            team_id=team.id,
            assignment_id=assignment_id,
            church_id=team.church_id,
        )
        self.db.add(row)
        commit(self.db, f"Team member add team={team.id} boy={boy.id}")
        return self._serialize([row])[0]

    def bulk(self, data: TeamMemberBulkCreate) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id)
        wanted = list(dict.fromkeys(data.boy_ids))
        added = 0
        for boy_id in wanted:
            boy = self._boy(boy_id, team)
            assignment_id = self._assignment_id(boy, team)
            exists = (
                self.db.query(TeamAssignment.id)
                .filter(
                    TeamAssignment.team_id == team.id,
                    TeamAssignment.assignment_id == assignment_id,
                )
                .first()
            )
            if exists is not None:
                continue
            self.db.add(
                TeamAssignment(
                    team_id=team.id,
                    assignment_id=assignment_id,
                    church_id=team.church_id,
                )
            )
            added += 1
        commit(self.db, f"Team member bulk team={team.id} added={added}")
        return {
            "team_id": team.id,
            "requested": len(data.boy_ids),
            "added": added,
            "skipped": len(data.boy_ids) - added,
        }

    def update(self, row_id: int, data: TeamMemberUpdate) -> dict:
        row = self._row(row_id)
        ensure_manager(self.user)
        team = self._team(data.team_id) if data.team_id is not None else self._team(row.team_id)
        boy_id = data.boy_id
        if boy_id is None:
            boy_id = self._serialize([row])[0]["boy_id"]
        boy = self._boy(boy_id, team)
        row.team_id = team.id
        row.assignment_id = self._assignment_id(boy, team)
        row.church_id = team.church_id
        commit(self.db, f"Team member update id={row_id}")
        return self._serialize([row])[0]

    def unassign(self, data: TeamMemberUnassign) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id) if data.team_id is not None else None
        removed = 0
        for boy_id in dict.fromkeys(data.boy_ids):
            boy = get_or_404(self.db, Boy, boy_id, "Boy")
            ensure_boy_access(self.db, self.user, boy)
            assignment_ids = assignment_ids_for_boys(
                self.db,
                [boy.id],
                team.class_id if team is not None else boy.class_id,
            )
            query = self.query().filter(
                TeamAssignment.assignment_id.in_(assignment_ids)
            )
            if team is not None:
                query = query.filter(TeamAssignment.team_id == team.id)
            for row in query.all():
                self.db.delete(row)
                removed += 1
        commit(self.db, f"Team member unassign removed={removed}")
        return {"removed": removed}

    def delete(self, row_id: int) -> None:
        row = self._row(row_id)
        ensure_manager(self.user)
        self.db.delete(row)
        commit(self.db, f"Team member delete id={row_id}")

    def _row(self, row_id: int) -> TeamAssignment:
        row = self.query().filter(TeamAssignment.id == row_id).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Team member {row_id} not found.",
            )
        return row

    def _team(self, team_id: int) -> Team:
        scope = scoped_team(self.db, self.user, team_id)
        if scope is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Team {team_id} not found.",
            )
        return get_or_404(self.db, Team, scope.team_id, "Team")

    def _boy(self, boy_id: int, team: Team) -> Boy:
        boy = get_or_404(self.db, Boy, boy_id, "Boy")
        ensure_boy_access(self.db, self.user, boy)
        if boy.church_id != team.church_id or boy.class_id != team.class_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Boy '{boy.boy_name}' is not in that team's church/class.",
            )
        return boy

    def _assignment_id(self, boy: Boy, team: Team) -> int:
        ids = assignment_ids_for_boys(self.db, [boy.id], team.class_id)
        if not ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Boy '{boy.boy_name}' has no assignment in that class.",
            )
        assignment = get_or_404(
            self.db, UserAssignment, ids[0], "Boy assignment"
        )
        if (
            assignment.church_id != team.church_id
            or assignment.class_id != team.class_id
            or assignment.is_active is False
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Boy '{boy.boy_name}' has no active assignment in that team.",
            )
        return assignment.id

    def _serialize(self, rows: list[TeamAssignment]) -> list[dict]:
        if not rows:
            return []
        person_ids = [row.assignment.person_id for row in rows]
        boy_ids = boy_ids_for_persons(self.db, person_ids)
        missing = [person_id for person_id in person_ids if person_id not in boy_ids]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A team assignment has no matching boy record.",
            )
        boys = {
            boy.id: boy
            for boy in self.db.query(Boy).filter(
                Boy.id.in_([boy_ids[person_id] for person_id in person_ids])
            )
        }
        return [
            {
                "id": row.id,
                "church_id": row.church_id,
                "team_id": row.team_id,
                "assignment_id": row.assignment_id,
                "boy_id": boy_ids[row.assignment.person_id],
                "boy_name": boys[boy_ids[row.assignment.person_id]].boy_name,
                "team_name": row.team.team_name,
                "created_at": row.created_at,
            }
            for row in rows
        ]
