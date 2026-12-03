"""Follow-up: one row per contact a servant logs with one boy."""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Query

from app.core.data.base import BaseService
from app.core.data.common import (
    STAFF,
    apply_update,
    assignment_ids_for_boys,
    assignment_ids_for_teachers,
    commit,
    ensure_my_church,
    ensure_my_class,
    ensure_roles,
    get_or_404,
    person_id_for_user,
    scope_follow_ups,
    scoped_team,
)
from app.models.enums import RoleEnum
from app.features.follow_up.models.follow_up import FollowUp
from app.features.follow_up.schemas.follow_up import FollowUpCreate, FollowUpUpdate
from app.features.role.models.role import Role
from app.features.user_assignment.models.user_assignment import UserAssignment


class FollowUpService(BaseService):
    """``class_id`` is the boy's class on ``action_date`` - a snapshot, kept so
    history survives a promotion.

    Both people are named by their ``user_assignments`` row: the boy's ``BOY``
    assignment and the servant's ``TEACHER`` assignment.

    read : super_admin all | admin his class | teacher his own rows | boy his own
    write: super_admin all | admin his class | teacher his own rows
    """

    def query(self) -> Query:
        return scope_follow_ups(self.db, self.db.query(FollowUp), self.user)

    # ------------------------------------------------------------------ read
    def get(self, record_id: int) -> FollowUp:
        record = self.query().filter(FollowUp.id == record_id).first()
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Follow-up {record_id} not found.",
            )
        return record

    def list(
        self,
        class_id: int | None = None,
        teacher_id: int | None = None,
        boy_id: int | None = None,
        team_id: int | None = None,
        action_date: date | None = None,
    ) -> list[FollowUp]:
        """List follow-ups.

        ``teacher_id`` / ``boy_id`` remain the public query parameters (the
        frontend and the reports have always used the person ids); they are
        translated here to the assignments the table now stores.
        """
        query = self.query()
        if class_id is not None:
            self.ensure_class(class_id)
            query = query.filter(FollowUp.class_id == class_id)
        if teacher_id is not None:
            query = query.filter(
                FollowUp.teacher_assignment_id.in_(
                    assignment_ids_for_teachers(self.db, [teacher_id], class_id)
                )
            )
        if boy_id is not None:
            query = query.filter(
                FollowUp.boy_assignment_id.in_(
                    assignment_ids_for_boys(self.db, [boy_id], class_id)
                )
            )
        team = scoped_team(self.db, self.user, team_id)
        if team is not None:
            boy_assignments = assignment_ids_for_boys(
                self.db, team.boy_ids, team.class_id
            )
            teacher_assignments = assignment_ids_for_teachers(
                self.db, team.teacher_ids, team.class_id
            )
            query = query.filter(
                or_(
                    FollowUp.boy_assignment_id.in_(boy_assignments),
                    FollowUp.teacher_assignment_id.in_(teacher_assignments),
                )
            )
        if action_date is not None:
            query = query.filter(FollowUp.action_date == action_date)
        return query.order_by(FollowUp.action_date.desc(), FollowUp.id.desc()).all()

    # ----------------------------------------------------------------- write
    def create(self, data: FollowUpCreate) -> FollowUp:
        ensure_roles(self.user, *STAFF)
        teacher_assignment = self._resolve_teacher_assignment(
            data.teacher_assignment_id
        )
        boy_assignment = self._resolve_boy_assignment(data.boy_assignment_id)
        if (
            teacher_assignment.class_id != boy_assignment.class_id
            or teacher_assignment.church_id != boy_assignment.church_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The boy and the servant must be in the same class.",
            )

        record = FollowUp(
            teacher_assignment_id=teacher_assignment.id,
            boy_assignment_id=boy_assignment.id,
            church_id=boy_assignment.church_id,
            class_id=boy_assignment.class_id,  # snapshot taken now
            action_date=data.action_date or date.today(),
            status=data.status,
            note=data.note,
            recorded_by=self.user_id,
        )
        self.db.add(record)
        commit(
            self.db,
            "FollowUp create "
            f"boy_assignment={boy_assignment.id} "
            f"teacher_assignment={teacher_assignment.id}",
        )
        return record

    def update(self, record_id: int, data: FollowUpUpdate) -> FollowUp:
        record = self.get(record_id)
        self._ensure_may_edit(record)
        apply_update(
            record,
            data,
            skip=("teacher_assignment_id", "boy_assignment_id", "class_id"),
        )
        commit(self.db, f"FollowUp update id={record_id}")
        return record

    def delete(self, record_id: int) -> None:
        record = self.get(record_id)
        self.ensure_manager()
        self.db.delete(record)
        commit(self.db, f"FollowUp delete id={record_id}")

    # -------------------------------------------------------------- internals
    def _resolve_teacher_assignment(self, assignment_id: int) -> UserAssignment:
        assignment = self._resolve_assignment(
            assignment_id, "TEACHER", "Teacher assignment"
        )
        if self.user.role == RoleEnum.TEACHER:
            person_id = person_id_for_user(self.db, self.user)
            if person_id is None or assignment.person_id != person_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You can only log follow-ups for yourself.",
                )
        return assignment

    def _resolve_boy_assignment(self, assignment_id: int) -> UserAssignment:
        return self._resolve_assignment(assignment_id, "BOY", "Boy assignment")

    def _resolve_assignment(
        self, assignment_id: int, role_name: str, label: str
    ) -> UserAssignment:
        assignment = get_or_404(self.db, UserAssignment, assignment_id, label)
        role = self.db.get(Role, assignment.role_id)
        if role is None or role.name != role_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"That assignment is not a {role_name.lower()} assignment.",
            )
        if assignment.class_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A follow-up needs an assignment inside a class.",
            )
        if assignment.is_active is False:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot record a follow-up for an inactive assignment.",
            )
        ensure_my_church(self.db, self.user, assignment.church_id)
        ensure_my_class(self.db, self.user, assignment.class_id)
        return assignment

    def _ensure_may_edit(self, record: FollowUp) -> None:
        ensure_roles(self.user, *STAFF)
        if self.user.role != RoleEnum.TEACHER:
            return
        person_id = person_id_for_user(self.db, self.user)
        assignment = self.db.get(UserAssignment, record.teacher_assignment_id)
        if (
            person_id is None
            or assignment is None
            or assignment.person_id != person_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You can only edit your own follow-ups.",
            )
