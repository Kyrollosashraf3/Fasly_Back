"""lessons: assignments service methods."""

from __future__ import annotations
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, joinedload
from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    can_see_class_plan,
    commit,
    deny,
    effective_role_enums,
    ensure_class_planner,
    ensure_lesson_reader,
    ensure_lesson_writer,
    has_role,
    is_unrestricted,
    lesson_class,
    my_class_ids,
    user_active_assignments,
)
from app.core.notifications.sender import deliver
from app.db.database import SessionLocal
from app.features.lessons.models.lesson import (
    LESSON_TYPE_DEFAULTS,
    Lesson,
    LessonKind,
)
from app.features.lessons.models.lesson_assign import LessonAssign
from app.features.lessons.models.mission import Mission
from app.features.lessons.schemas.assignment import AssignCreateItem, AssignUpdate
from app.features.lessons.schemas.lesson import LessonCreate, LessonUpdate
from app.features.notification.models.notification_inbox import NotificationInbox
from app.features.notification.models.notification_log import NotificationLog
from app.features.notification.models.push_device import PushDevice
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum

from ._shared import *  # noqa: F401,F403

class LessonAssignmentsMixin:
    def add_assignments(
        self, lesson_id: int, items: list[AssignCreateItem]
    ) -> dict[str, Any]:
        ensure_lesson_writer(self.user)
        lesson = self._lesson(lesson_id)
        if lesson.kind == LessonKind.CONSTANT.value:
            raise HTTPException(
                status_code=422,
                detail="الفقرات الثابتة بتتوزع تلقائيًا؛ استخدم التخطي.",
            )
        created: list[LessonAssign] = []
        skipped: list[dict[str, Any]] = []
        for item in items:
            ensure_class_planner(self.db, self.user, item.class_id)
            minutes = item.minutes if item.minutes is not None else lesson.minutes
            if minutes is None:
                raise HTTPException(
                    status_code=422,
                    detail="المدة مطلوبة لفقرة من غير مدة افتراضية.",
                )
            exists = (
                self.db.query(LessonAssign.id)
                .filter(
                    LessonAssign.lesson_id == lesson.id,
                    LessonAssign.class_id == item.class_id,
                    LessonAssign.date == item.date,
                )
                .first()
            )
            if exists is not None:
                skipped.append({"class_id": item.class_id, "date": item.date})
                continue
            assignment = LessonAssign(
                lesson_id=lesson.id,
                class_id=item.class_id,
                date=item.date,
                minutes=minutes,
                sort_order=(
                    item.sort_order
                    if item.sort_order is not None
                    else lesson.sort_order
                ),
                is_skipped=False,
                created_by=self.user_id,
            )
            self.db.add(assignment)
            self.db.flush()
            created.append(assignment)
        self._commit_lessons(f"add assignments lesson={lesson_id}")
        return {
            "created": [self._assign_out(row) for row in created],
            "skipped": skipped,
        }

    def update_assignment(
        self,
        assign_id: int,
        data: AssignUpdate,
        background: BackgroundTasks | None = None,
    ) -> dict[str, Any]:
        assignment = self._assignment(assign_id)
        ensure_class_planner(self.db, self.user, assignment.class_id)
        fields = data.model_fields_set
        new_date = data.date if "date" in fields and data.date is not None else assignment.date
        if new_date != assignment.date:
            clash = (
                self.db.query(LessonAssign.id)
                .filter(
                    LessonAssign.lesson_id == assignment.lesson_id,
                    LessonAssign.class_id == assignment.class_id,
                    LessonAssign.date == new_date,
                    LessonAssign.id != assignment.id,
                )
                .first()
            )
            if clash is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="الفقرة موجودة بالفعل في اليوم ده للفصل.",
                )
        schedule_changed = (
            new_date != assignment.date
            or ("minutes" in fields and data.minutes != assignment.minutes)
        )
        assignment.date = new_date
        if "minutes" in fields:
            assignment.minutes = data.minutes
        if "sort_order" in fields and data.sort_order is not None:
            assignment.sort_order = data.sort_order
        if "is_skipped" in fields and data.is_skipped is not None:
            assignment.is_skipped = data.is_skipped
        self._commit_lessons(f"update assignment id={assign_id}")
        if schedule_changed and assignment.missions:
            self._notify(
                background,
                assignment.missions,
                "تعديل فقرة",
                f"تم تعديل فقرة «{assignment.lesson.type}» يوم {assignment.date}.",
                f"lesson-assign-{assignment.id}",
            )
        return self._assign_out(self._assignment(assign_id))

    def delete_assignment(self, assign_id: int, force: bool = False) -> None:
        assignment = self._assignment(assign_id)
        lesson = assignment.lesson
        if assignment.missions and not force:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="التوزيع عليه مهام خدام؛ استخدم force=true للحذف.",
            )
        if lesson.kind == LessonKind.CONSTANT.value:
            raise HTTPException(
                status_code=422, detail="استخدم التخطي بدل حذف توزيع الفقرة الثابتة."
            )
        if not (
            is_unrestricted(self.user)
            or has_role(self.user, RoleEnum.GENERAL_ADMIN)
        ):
            ensure_class_planner(self.db, self.user, assignment.class_id)
            if lesson.kind != LessonKind.ONCE.value:
                deny("أمين الفصل يحذف توزيع المرة الواحدة لفصله فقط.")
        else:
            ensure_class_planner(self.db, self.user, assignment.class_id)
        self.db.delete(assignment)
        commit(self.db, f"delete assignment id={assign_id}")

    def replace_missions(
        self,
        assign_id: int,
        teacher_ids: list[int],
        background: BackgroundTasks | None = None,
    ) -> list[dict[str, Any]]:
        assignment = self._assignment(assign_id)
        ensure_class_planner(self.db, self.user, assignment.class_id)
        teachers = self._teacher_assignments(
            teacher_ids, assignment.class_id, assignment.lesson.church_id
        )
        wanted = {teacher.id: teacher for teacher in teachers}
        existing = {
            mission.teacher_user_assign_id: mission for mission in assignment.missions
        }
        for teacher_id, mission in existing.items():
            if teacher_id not in wanted:
                self.db.delete(mission)
        added: list[UserAssignment] = []
        for teacher_id, teacher in wanted.items():
            if teacher_id not in existing:
                self.db.add(
                    Mission(
                        lesson_assign_id=assignment.id,
                        teacher_user_assign_id=teacher_id,
                        created_by=self.user_id,
                    )
                )
                added.append(teacher)
        self._commit_lessons(f"replace missions assign={assign_id}")
        if added:
            self._notify_rows(
                background,
                added,
                "فقرة جديدة عليك",
                f"تم تعيينك على فقرة «{assignment.lesson.type}» يوم {assignment.date}.",
                f"lesson-assign-{assignment.id}",
            )
        fresh = self._assignment(assign_id)
        return self._missions_out(fresh)

    def _teacher_assignments(
        self, teacher_ids: list[int], class_id: int, church_id: int
    ) -> list[UserAssignment]:
        ids = list(dict.fromkeys(int(item) for item in teacher_ids))
        if not ids:
            return []
        rows = (
            self.db.query(UserAssignment)
            .options(joinedload(UserAssignment.person), joinedload(UserAssignment.role))
            .filter(UserAssignment.id.in_(ids))
            .all()
        )
        by_id = {row.id: row for row in rows}
        for teacher_id in ids:
            assignment = by_id.get(teacher_id)
            if assignment is None:
                raise HTTPException(
                    status_code=422, detail=f"الخادم {teacher_id} غير موجود."
                )
            name = (
                assignment.person.full_name
                if assignment.person is not None
                else f"#{teacher_id}"
            )
            if assignment.church_id != church_id:
                raise HTTPException(
                    status_code=422, detail=f"الخادم {name} من كنيسة تانية."
                )
            if not assignment.is_active:
                raise HTTPException(
                    status_code=422, detail=f"تعيين الخادم {name} غير نشط."
                )
            if assignment.class_id != class_id:
                raise HTTPException(
                    status_code=422, detail=f"الخادم {name} مش من خدام الفصل ده."
                )
            if assignment.role is None or assignment.role.name == "BOY":
                raise HTTPException(
                    status_code=422, detail=f"{name} مش خادم؛ الأولاد ممنوعين."
                )
        return [by_id[teacher_id] for teacher_id in ids]
