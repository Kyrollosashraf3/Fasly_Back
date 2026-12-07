"""Friday attendance sheet - one row per (user assignment, date)."""
from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status

from app.core.data.base import WeeklySheetService

from app.core.data.common import (
    STAFF,
    assignment_ids_for_boys,
    commit,
    ensure_my_church,
    ensure_my_class,
    ensure_roles,
    get_or_404,
    person_id_for_user,
    scope_attendance,
    scoped_team,
)
from app.features.attendance.models.attend import Attend
from app.features.attendance.schemas.attend import (
    AttendBulkCreate,
    AttendCreate,
    AttendUpdate,
)
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum


class AttendanceService(WeeklySheetService):
    """``class_id`` on every row is a snapshot of the assignment's class on
    ``date``, so moving people to another class never rewrites history.

    read : super_admin all | admin his class | teacher his class | person himself
    write: super_admin all | admin his class | teacher his class
    """

    model = Attend
    person = UserAssignment
    person_fk = "user_assignment_id"
    person_attr = "user_assignment"
    person_label = "User assignment"
    label = "Attendance"
    FLAG_FIELDS = ("present", "liturgy")

    def query(self):
        return scope_attendance(self.db, self.db.query(Attend), self.user)

    def list(
        self,
        class_id: int | None = None,
        action_date: date | None = None,
        team_id: int | None = None,
    ) -> list:
        """Same sheet as the base service, with an optional team filter."""
        query = self.query()
        if class_id is not None:
            self.ensure_class(class_id)
            query = query.filter(Attend.class_id == class_id)
        if action_date is not None:
            query = query.filter(Attend.date == action_date)
        team = scoped_team(self.db, self.user, team_id)
        if team is not None:
            query = query.filter(
                Attend.user_assignment_id.in_(
                    assignment_ids_for_boys(self.db, team.boy_ids, team.class_id)
                )
            )
        return query.order_by(Attend.date.desc(), Attend.id.desc()).all()

    def _assignment(self, assignment: UserAssignment) -> None:
        """Shared scope test for one attendance row's assignment."""
        if assignment.class_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Attendance needs an assignment inside a class.",
            )
        ensure_my_church(self.db, self.user, assignment.church_id)
        if self.user.role == RoleEnum.USER:
            if person_id_for_user(self.db, self.user) != assignment.person_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You can only view your own attendance.",
                )
            return
        ensure_roles(self.user, *STAFF)
        ensure_my_class(self.db, self.user, assignment.class_id)

    def can_read(self, assignment: UserAssignment) -> None:
        self._assignment(assignment)

    def can_write(self, assignment: UserAssignment) -> None:
        ensure_roles(self.user, *STAFF)
        self._assignment(assignment)

    def _person(self, person_id: int) -> UserAssignment:
        assignment = get_or_404(
            self.db, UserAssignment, person_id, self.person_label
        )
        self.can_read(assignment)
        self.can_write(assignment)
        if not assignment.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot record attendance for an inactive assignment.",
            )
        return assignment

    # route-facing signatures, kept explicit for the type hints
    def create(self, data: AttendCreate) -> Attend:
        return super().create(data)

    def create_bulk(self, data: AttendBulkCreate) -> list[Attend]:
        return super().create_bulk(data)

    def update(self, record_id: int, data: AttendUpdate) -> Attend:
        return super().update(record_id, data)

    def delete(self, record_id: int) -> None:
        """Remove one saved row.

        The sheet only ever holds «حاضر» rows, so unticking a person means his
        row goes away — an absent person keeps no record at all. That is a
        correction the servant who records attendance must be able to make, so
        delete is open to every writer of the class (unlike the base's
        amin-only delete).
        """
        record = self.get(record_id)
        self.can_write(getattr(record, self.person_attr))
        self.db.delete(record)
        commit(self.db, f"{self.label} delete id={record_id}")
