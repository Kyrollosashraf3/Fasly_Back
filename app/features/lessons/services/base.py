"""lessons: base service methods."""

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
from app.features.image.models.image import Image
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

class LessonBaseMixin:
    def church_id(self) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if selected is None:
                deny("اختار الكنيسة أولًا.")
            return int(selected)
        if self.user.church_id is None:
            deny("الحساب غير مرتبط بكنيسة.")
        return int(self.user.church_id)

    def _class(self, class_id: int | None) -> SchoolClass:
        return lesson_class(self.db, self.user, class_id)

    def _lesson(self, lesson_id: int) -> Lesson:
        lesson = (
            self.db.query(Lesson)
            .options(joinedload(Lesson.creator))
            .filter(Lesson.id == lesson_id)
            .first()
        )
        if lesson is None or lesson.church_id != self.church_id():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="الفقرة غير موجودة."
            )
        return lesson

    def _assignment(self, assign_id: int) -> LessonAssign:
        assignment = (
            self.db.query(LessonAssign)
            .options(
                joinedload(LessonAssign.lesson),
                joinedload(LessonAssign.class_),
                joinedload(LessonAssign.missions),
                joinedload(LessonAssign.creator),
            )
            .filter(LessonAssign.id == assign_id)
            .first()
        )
        if assignment is None or assignment.lesson.church_id != self.church_id():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="التوزيع غير موجود."
            )
        return assignment

    def _assign_out(self, assignment: LessonAssign) -> dict[str, Any]:
        return {
            "id": assignment.id,
            "class_id": assignment.class_id,
            "class_name": assignment.class_.name if assignment.class_ else None,
            "date": assignment.date,
            "minutes": assignment.minutes,
            "sort_order": assignment.sort_order,
            "is_skipped": bool(assignment.is_skipped),
        }

    def _missions_out(self, assignment: LessonAssign) -> list[dict[str, Any]]:
        return [
            {
                "id": mission.id,
                "teacher_id": mission.teacher_user_assign_id,
                "teacher_name": (
                    mission.teacher.person.full_name
                    if mission.teacher is not None and mission.teacher.person is not None
                    else None
                ),
            }
            for mission in assignment.missions
        ]

    def _lesson_out(self, lesson: Lesson) -> dict[str, Any]:
        assignments = (
            self.db.query(LessonAssign)
            .options(joinedload(LessonAssign.class_))
            .filter(LessonAssign.lesson_id == lesson.id)
            .order_by(LessonAssign.date, LessonAssign.sort_order, LessonAssign.id)
            .all()
        )
        return {
            "id": lesson.id,
            "church_id": lesson.church_id,
            "kind": lesson.kind,
            "type": lesson.type,
            "address": lesson.address,
            "description": lesson.description,
            "reference": lesson.reference,
            "minutes": lesson.minutes,
            "sort_order": lesson.sort_order,
            "weekday": lesson.weekday,
            "is_active": bool(lesson.is_active),
            "created_by": lesson.created_by,
            "created_by_name": lesson.creator.display_name if lesson.creator else None,
            "created_at": lesson.created_at,
            "updated_at": lesson.updated_at,
            "assignments": [self._assign_out(row) for row in assignments],
        }

    def _files_by_assign(self, assign_ids) -> dict[int, list[Image]]:
        """Attached PDFs/files per assignment in one query."""
        ids = sorted({int(item) for item in assign_ids if item is not None})
        if not ids:
            return {}
        rows = (
            self.db.query(Image)
            .options(joinedload(Image.uploader))
            .filter(Image.lesson_assign_id.in_(ids))
            .order_by(Image.created_at, Image.id)
            .all()
        )
        grouped: dict[int, list[Image]] = {}
        for row in rows:
            grouped.setdefault(row.lesson_assign_id, []).append(row)
        return grouped

    def _notify(
        self,
        background: BackgroundTasks | None,
        missions: list[Mission],
        title: str,
        body: str,
        tag: str,
    ) -> None:
        teachers = [
            mission.teacher
            for mission in missions
            if mission.teacher is not None
        ]
        self._notify_rows(background, teachers, title, body, tag)

    def _notify_rows(
        self,
        background: BackgroundTasks | None,
        teachers: list[UserAssignment],
        title: str,
        body: str,
        tag: str,
    ) -> None:
        if background is None or not teachers:
            return
        person_ids = [teacher.person_id for teacher in teachers]
        user_ids = [
            user_id
            for (user_id,) in self.db.query(User.id)
            .filter(
                User.person_id.in_(person_ids),
                User.church_id == self.church_id(),
            )
            .all()
        ]
        if not user_ids:
            return
        background.add_task(
            send_lessons_notification,
            self.church_id(),
            sorted(set(user_ids)),
            title,
            body,
            tag,
        )

    def _commit_lessons(self, context: str) -> None:
        from sqlalchemy.exc import IntegrityError

        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            logger.info("Lessons constraint conflict while %s: %s", context, exc.orig)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="الفقرة موجودة بالفعل في اليوم ده للفصل.",
            ) from exc
        except Exception:
            self.db.rollback()
            logger.exception("Database error while %s", context)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="حدث خطأ أثناء حفظ بيانات الفقرات.",
            ) from None

    def _drop_future_unassigned(self, lesson: Lesson) -> None:
        """عند تعطيل فقرة ثابتة: احذف توزيعاتها المستقبلية اللي من غير خدام."""
        future = (
            self.db.query(LessonAssign)
            .options(joinedload(LessonAssign.missions))
            .filter(
                LessonAssign.lesson_id == lesson.id,
                LessonAssign.date > today(),
            )
            .all()
        )
        for assignment in future:
            if not assignment.missions:
                self.db.delete(assignment)
