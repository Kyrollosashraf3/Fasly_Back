"""Servants assigned to a team through their TEACHER user assignment."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    assignment_ids_for_teachers,
    commit,
    ensure_manager,
    ensure_staff,
    get_or_404,
    my_class_ids,
    scope_church,
    scoped_team,
    teacher_ids_for_persons,
)
from app.features.role.models.role import Role
from app.features.team.models.team import Team
from app.features.team.models.team_assignment import TeamAssignment
from app.features.team.schemas.team_teacher import (
    TeamTeacherBulkCreate,
    TeamTeacherCreate,
    TeamTeacherUnassign,
    TeamTeacherUpdate,
)
from app.features.teacher.models.teacher import Teacher
from app.features.user_assignment.models.user_assignment import UserAssignment


class TeamTeacherService(BaseService):
    """Compatibility API for servant memberships backed by team_assignments."""

    def query(self) -> Query:
        ensure_staff(self.user)
        query = (
            scope_church(self.db.query(TeamAssignment), TeamAssignment, self.user)
            .join(Team, TeamAssignment.team_id == Team.id)
            .join(UserAssignment, TeamAssignment.assignment_id == UserAssignment.id)
            .join(Role, UserAssignment.role_id == Role.id)
            .filter(Role.name == "TEACHER")
        )
        mine = my_class_ids(self.db, self.user)
        return query if mine is None else query.filter(Team.class_id.in_(mine))

    def list(
        self, team_id: int | None = None, teacher_id: int | None = None
    ) -> list[dict]:
        query = self.query()
        if team_id is not None:
            self._team(team_id)
            query = query.filter(TeamAssignment.team_id == team_id)
        if teacher_id is not None:
            ids = assignment_ids_for_teachers(self.db, [teacher_id])
            query = query.filter(TeamAssignment.assignment_id.in_(ids))
        return self._serialize(query.order_by(TeamAssignment.id).all())

    def get(self, row_id: int) -> dict:
        row = self._row(row_id)
        return self._serialize([row])[0]

    def create(self, data: TeamTeacherCreate) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id)
        servant = self._teacher(data.teacher_id, team)
        assignment_id = self._assignment_id(servant, team)
        row = TeamAssignment(
            team_id=team.id,
            assignment_id=assignment_id,
            church_id=team.church_id,
        )
        self.db.add(row)
        commit(self.db, f"Team teacher add team={team.id} teacher={servant.id}")
        return self._serialize([row])[0]

    def bulk(self, data: TeamTeacherBulkCreate) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id)
        wanted = list(dict.fromkeys(data.teacher_ids))
        added = 0
        for teacher_id in wanted:
            servant = self._teacher(teacher_id, team)
            assignment_id = self._assignment_id(servant, team)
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
        commit(self.db, f"Team teacher bulk team={team.id} added={added}")
        return {
            "team_id": team.id,
            "requested": len(data.teacher_ids),
            "added": added,
            "skipped": len(data.teacher_ids) - added,
        }

    def update(self, row_id: int, data: TeamTeacherUpdate) -> dict:
        row = self._row(row_id)
        ensure_manager(self.user)
        team = (
            self._team(data.team_id)
            if data.team_id is not None
            else self._team(row.team_id)
        )
        teacher_id = data.teacher_id
        if teacher_id is None:
            teacher_id = self._serialize([row])[0]["teacher_id"]
        servant = self._teacher(teacher_id, team)
        row.team_id = team.id
        row.assignment_id = self._assignment_id(servant, team)
        row.church_id = team.church_id
        commit(self.db, f"Team teacher update id={row_id}")
        return self._serialize([row])[0]

    def unassign(self, data: TeamTeacherUnassign) -> dict:
        ensure_manager(self.user)
        team = self._team(data.team_id) if data.team_id is not None else None
        removed = 0
        for teacher_id in dict.fromkeys(data.teacher_ids):
            servant = get_or_404(self.db, Teacher, teacher_id, "Servant")
            ids = assignment_ids_for_teachers(
                self.db,
                [servant.id],
                team.class_id if team is not None else None,
            )
            query = self.query().filter(TeamAssignment.assignment_id.in_(ids))
            if team is not None:
                query = query.filter(TeamAssignment.team_id == team.id)
            for row in query.all():
                self.db.delete(row)
                removed += 1
        commit(self.db, f"Team teacher unassign removed={removed}")
        return {"removed": removed}

    def delete(self, row_id: int) -> None:
        row = self._row(row_id)
        ensure_manager(self.user)
        self.db.delete(row)
        commit(self.db, f"Team teacher delete id={row_id}")

    def _row(self, row_id: int) -> TeamAssignment:
        row = self.query().filter(TeamAssignment.id == row_id).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Team teacher {row_id} not found.",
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

    def _teacher(self, teacher_id: int, team: Team) -> Teacher:
        servant = get_or_404(self.db, Teacher, teacher_id, "Servant")
        if servant.church_id != team.church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Servant '{servant.teacher_name}' is not in that team's church.",
            )
        return servant

    def _assignment_id(self, servant: Teacher, team: Team) -> int:
        ids = assignment_ids_for_teachers(self.db, [servant.id], team.class_id)
        if not ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Servant '{servant.teacher_name}' has no assignment in that class.",
            )
        assignment = get_or_404(
            self.db, UserAssignment, ids[0], "Teacher assignment"
        )
        if (
            assignment.church_id != team.church_id
            or assignment.class_id != team.class_id
            or assignment.is_active is False
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Servant '{servant.teacher_name}' has no active assignment "
                    "in that team."
                ),
            )
        return assignment.id

    def _serialize(self, rows: list[TeamAssignment]) -> list[dict]:
        if not rows:
            return []
        person_ids = [row.assignment.person_id for row in rows]
        teacher_ids = teacher_ids_for_persons(self.db, person_ids)
        missing = [
            person_id for person_id in person_ids if person_id not in teacher_ids
        ]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A team assignment has no matching servant record.",
            )
        teachers = {
            teacher.id: teacher
            for teacher in self.db.query(Teacher).filter(
                Teacher.id.in_([teacher_ids[person_id] for person_id in person_ids])
            )
        }
        return [
            {
                "id": row.id,
                "church_id": row.church_id,
                "team_id": row.team_id,
                "assignment_id": row.assignment_id,
                "teacher_id": teacher_ids[row.assignment.person_id],
                "teacher_name": teachers[
                    teacher_ids[row.assignment.person_id]
                ].teacher_name,
                "team_name": row.team.team_name,
                "created_at": row.created_at,
            }
            for row in rows
        ]
