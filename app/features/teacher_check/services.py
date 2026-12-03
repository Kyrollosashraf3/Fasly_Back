"""Friday review the amin runs over the servants of his class."""
from __future__ import annotations

from fastapi import HTTPException, status

from app.core.data.base import WeeklySheetService
from app.core.data.common import (
    assignment_ids_for_teachers,
    deny,
    ensure_teacher_access,
    get_or_404,
    scope_checks,
)
from app.models.enums import RoleEnum
from app.features.teacher.models.teacher import Teacher
from app.features.teacher_check.models.teacher_check import TeacherCheck
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.teacher_check.schemas.teacher_check import (
    TeacherCheckBulkCreate,
    TeacherCheckCreate,
    TeacherCheckUpdate,
)


class TeacherCheckService(WeeklySheetService):
    """``class_id`` on every row is a snapshot of the servant's class on ``date``.

    read : super_admin all | admin his class | teacher himself  (a boy: 403)
    write: super_admin all | admin his class | teacher his own row
    """


    model = TeacherCheck
    person = Teacher
    person_fk = "teacher_id"
    person_attr = "teacher"
    person_label = "Servant"
    label = "Teacher check"

    def query(self):
        return scope_checks(self.db, self.db.query(TeacherCheck), self.user)

    def can_read(self, teacher: Teacher) -> None:
        ensure_teacher_access(self.db, self.user, teacher)

    def can_write(self, teacher: Teacher) -> None:
        if self.user.role == RoleEnum.TEACHER:
            if teacher.id != self.user.teacher_id:
                deny("You can only check yourself.")
            return
        self.ensure_manager()
        self.ensure_class(teacher.class_id)

    def _save(self, teacher: Teacher, data, action_date):
        record = super()._save(teacher, data, action_date)
        candidates = assignment_ids_for_teachers(
            self.db, [teacher.id], teacher.class_id
        )
        assignment_id = data.teacher_assignment_id
        if assignment_id is None:
            if len(candidates) != 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "A teacher_assignment_id is required when the servant "
                        "does not have exactly one matching assignment."
                    ),
                )
            assignment_id = candidates[0]
        elif assignment_id not in candidates:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The assignment does not belong to this servant and class.",
            )

        assignment = get_or_404(
            self.db, UserAssignment, assignment_id, "Teacher assignment"
        )
        record.teacher_assignment_id = assignment.id
        record.class_id = assignment.class_id
        record.church_id = assignment.church_id
        return record

    # route-facing signatures, kept explicit for the type hints
    def create(self, data: TeacherCheckCreate) -> TeacherCheck:
        return super().create(data)

    def create_bulk(self, data: TeacherCheckBulkCreate) -> list[TeacherCheck]:
        return super().create_bulk(data)

    def update(self, record_id: int, data: TeacherCheckUpdate) -> TeacherCheck:
        return super().update(record_id, data)
