"""Follow-up: one row per contact, either with a boy or with a servant."""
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
    ensure_manager,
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
    """``class_id`` is the followed-up person's class on ``action_date`` - a
    snapshot, kept so history survives a promotion.

    Both people are named by their ``user_assignments`` row: the visitor by a
    ``TEACHER`` assignment and the followed-up person by either a ``BOY``
    assignment (boy visit) or a ``TEACHER`` assignment (servant visit).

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
        follower = self._resolve_assignment(
            data.teacher_assignment_id,
            allowed_roles=("TEACHER",),
            label="Teacher assignment",
        )
        subject = self._resolve_assignment(
            data.boy_assignment_id,
            allowed_roles=("BOY", "TEACHER"),
            label="Followed-up assignment",
        )
        if follower.church_id != subject.church_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "The visitor and the followed-up person must be in the "
                    "same church."
                ),
            )

        if self._role_name(subject) == "BOY":
            self._authorize_boy_follow_up(follower, subject)
        else:
            self._authorize_servant_follow_up(follower, subject)

        record = FollowUp(
            teacher_assignment_id=follower.id,
            boy_assignment_id=subject.id,
            church_id=subject.church_id,
            # Historical snapshot of the followed-up person's class; NULL for a
            # servant who belongs to no class (e.g. a church-wide amin).
            class_id=subject.class_id,
            action_date=data.action_date or date.today(),
            status=data.status,
            note=data.note,
            recorded_by=self.user_id,
        )
        self.db.add(record)
        commit(
            self.db,
            "FollowUp create "
            f"subject_assignment={subject.id} "
            f"visitor_assignment={follower.id}",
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
    def _resolve_assignment(
        self,
        assignment_id: int,
        *,
        allowed_roles: tuple[str, ...],
        label: str,
    ) -> UserAssignment:
        assignment = get_or_404(self.db, UserAssignment, assignment_id, label)
        role_name = self._role_name(assignment)
        if role_name not in allowed_roles:
            expected = " / ".join(allowed_roles)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"That assignment must be a {expected} assignment.",
            )
        if assignment.is_active is False:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot record a follow-up for an inactive assignment.",
            )
        return assignment

    def _role_name(self, assignment: UserAssignment) -> str | None:
        role = self.db.get(Role, assignment.role_id)
        return role.name if role is not None else None

    def _authorize_boy_follow_up(
        self, follower: UserAssignment, boy: UserAssignment
    ) -> None:
        """A boy's visit: his own class servant must be the one visiting."""
        if (
            follower.class_id is None
            or boy.class_id is None
            or follower.class_id != boy.class_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The boy and the servant must be in the same class.",
            )
        ensure_my_church(self.db, self.user, follower.church_id)
        ensure_my_class(self.db, self.user, follower.class_id)
        ensure_my_class(self.db, self.user, boy.class_id)
        if self.user.role == RoleEnum.TEACHER:
            person_id = person_id_for_user(self.db, self.user)
            if person_id is None or follower.person_id != person_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You can only log follow-ups for yourself.",
                )

    def _authorize_servant_follow_up(
        self, follower: UserAssignment, subject: UserAssignment
    ) -> None:
        """A servant's follow-up: an amin visits one of the servants."""
        ensure_manager(self.user)
        ensure_my_church(self.db, self.user, subject.church_id)
        self._ensure_class_scope(subject.class_id, "followed-up servant")
        ensure_my_church(self.db, self.user, follower.church_id)
        self._ensure_class_scope(follower.class_id, "visitor")

    def _ensure_class_scope(self, class_id: int | None, who: str) -> None:
        if class_id is not None:
            ensure_my_class(self.db, self.user, class_id)
            return
        # No class: only a church-wide amin may handle that person.
        if self.user.role not in (RoleEnum.ABONA, RoleEnum.SUPER_ADMIN):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"The {who} is not attached to a class you can manage.",
            )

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
