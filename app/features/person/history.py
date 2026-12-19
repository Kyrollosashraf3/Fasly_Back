"""Person history: every assignment the person ever had, with its own records.

Records hang off ``user_assigns.id``, never off the current class, so closing an
assignment and opening a new one keeps the old year intact here.
"""

from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status
from sqlalchemy.orm import joinedload

from app.core.data.common import (
    deny,
    effective_role_enums,
    ensure_my_church,
    is_manager,
    is_only_boy,
    is_unrestricted,
    my_class_ids,
)
from app.features.attendance.models.attend import Attend
from app.features.follow_up.models.follow_up import FollowUp
from app.features.person.models.person import Person
from app.features.task_value.models.task_value import TaskValue
from app.features.teacher_check.models.teacher_check import TeacherCheck
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum

ALL_INCLUDES = ("attendance", "follow_ups", "checks", "tasks")


def _iso(value):
    if isinstance(value, (date,)):
        return value.isoformat()
    return value


class PersonHistoryService:
    def __init__(self, db, user):
        self.db = db
        self.user = user

    def get(self, person_id: int, include: str | None = None) -> dict:
        person = self.db.get(Person, person_id)
        if person is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Person {person_id} not found.",
            )
        wanted = self._includes(include)
        scope = self._access(person)

        assignments = (
            self.db.query(UserAssignment)
            .options(
                joinedload(UserAssignment.role),
                joinedload(UserAssignment.class_),
                joinedload(UserAssignment.service_year),
            )
            .filter(
                UserAssignment.person_id == person.id,
                UserAssignment.church_id == person.church_id,
            )
            .order_by(
                UserAssignment.created_at.desc(),
                UserAssignment.id.desc(),
            )
            .all()
        )

        history: list[dict] = []
        for assignment in assignments:
            entry = self._assignment_entry(assignment, scope, wanted)
            history.append(entry)
        return {
            "person": {
                "id": person.id,
                "full_name": person.full_name,
                "church_id": person.church_id,
            },
            "scope": scope,
            "history": history,
        }

    # ------------------------------------------------------------ access
    def _access(self, person: Person) -> str:
        """Return ``full`` or ``summary``; raise 403 otherwise."""
        if person.id == self.user.person_id:
            return "full"
        ensure_my_church(self.db, self.user, person.church_id)
        if is_unrestricted(self.user):
            return "full"
        if is_only_boy(self.user):
            deny("تقدر تشوف سجلك أنت بس.")
        roles = effective_role_enums(self.user)
        if RoleEnum.ABONA in roles:
            return "full"
        class_ids = set(my_class_ids(self.db, self.user) or [])
        current = (
            self.db.query(UserAssignment.class_id)
            .filter(
                UserAssignment.person_id == person.id,
                UserAssignment.church_id == person.church_id,
                UserAssignment.is_active.is_(True),
            )
            .all()
        )
        current_classes = {row[0] for row in current if row[0] is not None}
        if not (current_classes & class_ids):
            deny("تاريخ الشخص ده متاح للأشخاص اللي في فصلك الحالي بس.")
        if is_manager(self.user):
            return "full"
        if RoleEnum.TEACHER in roles:
            # A plain servant sees a summary of the boys currently in his class.
            return "summary"
        deny("مش مسموح تشوف تاريخ الشخص ده.")

    @staticmethod
    def _includes(include: str | None) -> set[str]:
        if not include:
            return set(ALL_INCLUDES)
        parts = {part.strip() for part in include.split(",") if part.strip()}
        return parts & set(ALL_INCLUDES)

    # ----------------------------------------------------------- entries
    def _assignment_entry(
        self, assignment: UserAssignment, scope: str, wanted: set[str]
    ) -> dict:
        attendance_count = (
            self.db.query(Attend.id)
            .filter(Attend.user_assignment_id == assignment.id)
            .count()
        )
        follow_up_count = (
            self.db.query(FollowUp.id)
            .filter(
                (FollowUp.boy_assignment_id == assignment.id)
                | (FollowUp.teacher_assignment_id == assignment.id)
            )
            .count()
        )
        checks_count = (
            self.db.query(TeacherCheck.id)
            .filter(TeacherCheck.teacher_assignment_id == assignment.id)
            .count()
        )
        tasks_count = (
            self.db.query(TaskValue.id)
            .filter(TaskValue.boy_assignment_id == assignment.id)
            .count()
        )
        entry = {
            "assignment_id": assignment.id,
            "service_year": (
                {
                    "id": assignment.service_year.id,
                    "name": assignment.service_year.name,
                    "starts_on": _iso(assignment.service_year.starts_on),
                    "ends_on": _iso(assignment.service_year.ends_on),
                    "is_current": assignment.service_year.is_current,
                }
                if assignment.service_year is not None
                else None
            ),
            "class_id": assignment.class_id,
            "class_name": (
                assignment.class_.name if assignment.class_ is not None else None
            ),
            "role_name": assignment.role.name if assignment.role is not None else None,
            "is_active": bool(assignment.is_active),
            "started_at": _iso(assignment.created_at),
            "ended_at": _iso(assignment.ended_at),
            "end_reason": assignment.end_reason,
            "summary": {
                "attendance_days": attendance_count,
                "follow_ups": follow_up_count,
                "checks": checks_count,
                "tasks": tasks_count,
            },
            "records": {"attendance": [], "follow_ups": [], "checks": [], "tasks": []},
        }
        if scope != "full":
            return entry
        records = entry["records"]
        if "attendance" in wanted:
            rows = (
                self.db.query(Attend)
                .filter(Attend.user_assignment_id == assignment.id)
                .order_by(Attend.date.desc())
                .all()
            )
            records["attendance"] = [
                {
                    "id": row.id,
                    "date": _iso(row.date),
                    "present": bool(row.present),
                    "liturgy": bool(row.liturgy),
                    "note": row.note,
                }
                for row in rows
            ]
        if "follow_ups" in wanted:
            rows = (
                self.db.query(FollowUp)
                .options(
                    joinedload(FollowUp.teacher_assignment).joinedload(
                        UserAssignment.person
                    ),
                    joinedload(FollowUp.boy_assignment).joinedload(
                        UserAssignment.person
                    ),
                )
                .filter(
                    (FollowUp.boy_assignment_id == assignment.id)
                    | (FollowUp.teacher_assignment_id == assignment.id)
                )
                .order_by(FollowUp.action_date.desc(), FollowUp.id.desc())
                .all()
            )
            records["follow_ups"] = [
                {
                    "id": row.id,
                    "date": _iso(row.action_date),
                    "status": (
                        row.status.value
                        if hasattr(row.status, "value")
                        else str(row.status)
                    ),
                    "note": row.note,
                    "direction": (
                        "for_person"
                        if row.boy_assignment_id == assignment.id
                        else "by_person"
                    ),
                    "other_name": (
                        row.teacher_assignment.person.full_name
                        if row.boy_assignment_id == assignment.id
                        and row.teacher_assignment is not None
                        and row.teacher_assignment.person is not None
                        else (
                            row.boy_assignment.person.full_name
                            if row.boy_assignment is not None
                            and row.boy_assignment.person is not None
                            else None
                        )
                    ),
                }
                for row in rows
            ]
        if "checks" in wanted:
            rows = (
                self.db.query(TeacherCheck)
                .filter(TeacherCheck.teacher_assignment_id == assignment.id)
                .order_by(TeacherCheck.date.desc(), TeacherCheck.id.desc())
                .all()
            )
            records["checks"] = [
                {
                    "id": row.id,
                    "date": _iso(row.date),
                    "attend": bool(row.attend),
                    "prepare": bool(row.prepare),
                    "liturgy": bool(row.liturgy),
                    "follow": bool(row.follow),
                    "teachers_meeting": bool(row.teachers_meeting),
                    "note": row.note,
                }
                for row in rows
            ]
        if "tasks" in wanted:
            rows = (
                self.db.query(TaskValue)
                .options(joinedload(TaskValue.task))
                .filter(TaskValue.boy_assignment_id == assignment.id)
                .order_by(TaskValue.action_date.desc(), TaskValue.id.desc())
                .all()
            )
            records["tasks"] = [
                {
                    "id": row.id,
                    "date": _iso(row.action_date),
                    "task_name": (
                        getattr(row.task, "name", None)
                        or getattr(row.task, "title", None)
                        if row.task is not None
                        else None
                    ),
                    "received": bool(row.received),
                }
                for row in rows
            ]
        return entry
