"""Friday review the amin runs over the servants of his class."""
from __future__ import annotations

from app.core.data.base import WeeklySheetService
from app.core.data.common import (
    SERVANT_ASSIGNMENT_ROLES,
    deny,
    ensure_manager,
    ensure_my_class,
    ensure_teacher_access,
    scope_checks,
)
from app.features.teacher_check.models.teacher_check import TeacherCheck
from app.features.teacher_check.schemas.teacher_check import (
    TeacherCheckBulkCreate,
    TeacherCheckCreate,
    TeacherCheckUpdate,
)
from app.features.user_assignment.models.user_assignment import UserAssignment


class TeacherCheckService(WeeklySheetService):
    """The "person" of each row is a servant ``UserAssignment``
    (``teacher_assignment_id``); ``class_id`` / ``church_id`` on the row are a
    snapshot of that assignment on ``date``.

    read : super_admin all | admin his class | teacher himself  (a boy: 403)
    write: manager inside his scope | teacher his own row
    """

    model = TeacherCheck
    person = UserAssignment
    person_fk = "teacher_assignment_id"
    person_attr = "teacher_assignment"
    person_label = "Servant"
    label = "Teacher check"
    FLAG_FIELDS = ("attend", "prepare", "liturgy", "follow", "teachers_meeting")
    # `teacher_id` is the wire name of `teacher_assignment_id` and a read-only
    # property on the model, so an incoming payload must not try to set it.
    IDENTITY = ("date", "teacher_id", "teacher_assignment_id")

    def query(self):
        return scope_checks(self.db, self.db.query(TeacherCheck), self.user)

    @staticmethod
    def _ensure_servant(assignment: UserAssignment) -> None:
        role = assignment.role.name if assignment.role is not None else None
        if role not in SERVANT_ASSIGNMENT_ROLES:
            deny("That assignment is not a servant assignment.")

    def can_read(self, assignment: UserAssignment) -> None:
        self._ensure_servant(assignment)
        ensure_teacher_access(self.db, self.user, assignment)

    def can_write(self, assignment: UserAssignment) -> None:
        self._ensure_servant(assignment)
        if assignment.person_id == self.user.person_id:
            # a servant may check himself (a plain teacher only himself)
            return
        ensure_manager(self.user)
        ensure_my_class(self.db, self.user, assignment.class_id)

    # route-facing signatures, kept explicit for the type hints
    def create(self, data: TeacherCheckCreate) -> TeacherCheck:
        return super().create(data)

    def create_bulk(self, data: TeacherCheckBulkCreate) -> list[TeacherCheck]:
        return super().create_bulk(data)

    def update(self, record_id: int, data: TeacherCheckUpdate) -> TeacherCheck:
        return super().update(record_id, data)