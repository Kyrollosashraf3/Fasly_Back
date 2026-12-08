"""lessons: library service methods."""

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

class LessonLibraryMixin:
    def list_types(self) -> dict[str, list[str]]:
        if not (is_unrestricted(self.user) or has_role(self.user, *(
            RoleEnum.ADMIN,
            RoleEnum.GENERAL_ADMIN,
            RoleEnum.ABONA,
        ))):
            deny("أنواع الفقرات متاحة لأمين الفصل فأعلى.")
        used = [
            row[0]
            for row in self.db.query(Lesson.type)
            .filter(Lesson.church_id == self.church_id())
            .distinct()
            .order_by(Lesson.type)
            .all()
            if row[0]
        ]
        return {"defaults": list(LESSON_TYPE_DEFAULTS), "used": used}

    def list_lessons(
        self,
        kind: LessonKind | None,
        q: str | None,
        is_active: bool | None,
        class_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict[str, Any]]:
        ensure_lesson_reader(self.user)
        query = self.db.query(Lesson).options(joinedload(Lesson.creator)).filter(
            Lesson.church_id == self.church_id()
        )
        if kind is not None:
            query = query.filter(Lesson.kind == kind.value)
        if is_active is not None:
            query = query.filter(Lesson.is_active.is_(is_active))
        if q and q.strip():
            needle = f"%{q.strip()}%"
            query = query.filter(
                or_(
                    Lesson.type.ilike(needle),
                    Lesson.address.ilike(needle),
                    Lesson.description.ilike(needle),
                )
            )
        conditions = []
        if class_id is not None:
            self._class(class_id)
            conditions.append(LessonAssign.class_id == class_id)
        if date_from is not None:
            conditions.append(LessonAssign.date >= date_from)
        if date_to is not None:
            conditions.append(LessonAssign.date <= date_to)
        if conditions:
            query = query.filter(Lesson.assigns.any(and_(*conditions)))
        lessons = query.order_by(Lesson.sort_order, Lesson.id).all()
        return [self._lesson_out(lesson) for lesson in lessons]

    def get_lesson(self, lesson_id: int) -> dict[str, Any]:
        ensure_lesson_reader(self.user)
        return self._lesson_out(self._lesson(lesson_id))

    def create_lesson(
        self,
        data: LessonCreate,
        background: BackgroundTasks | None = None,
    ) -> dict[str, Any]:
        church_id = self.church_id()
        if data.kind != LessonKind.ONCE:
            ensure_lesson_writer(self.user)
        for item in data.assignments:
            ensure_class_planner(self.db, self.user, item.class_id)

        lesson = Lesson(
            church_id=church_id,
            kind=data.kind.value,
            type=data.type,
            address=data.address,
            description=data.description,
            reference=data.reference,
            minutes=data.minutes,
            sort_order=data.sort_order,
            weekday=data.weekday,
            is_active=data.is_active,
            created_by=self.user_id,
        )
        self.db.add(lesson)
        self.db.flush()

        for item in data.assignments:
            minutes = item.minutes if item.minutes is not None else data.minutes
            if minutes is None and data.kind != LessonKind.CONSTANT:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="المدة مطلوبة لفقرة من غير مدة افتراضية.",
                )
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
            if data.teacher_ids:
                teachers = self._teacher_assignments(
                    data.teacher_ids, item.class_id, church_id
                )
                for teacher in teachers:
                    self.db.add(
                        Mission(
                            lesson_assign_id=assignment.id,
                            teacher_user_assign_id=teacher.id,
                            created_by=self.user_id,
                        )
                    )
                self._notify_rows(
                    background,
                    teachers,
                    f"فقرة جديدة: {lesson.type}",
                    f"تم تعيينك على فقرة «{lesson.type}» يوم {item.date}.",
                    f"lesson-assign-{assignment.id}",
                )

        self._commit_lessons("create lesson")
        self.db.refresh(lesson)
        return self._lesson_out(self._lesson(lesson.id))

    def update_lesson(
        self,
        lesson_id: int,
        data: LessonUpdate,
        background: BackgroundTasks | None = None,
    ) -> dict[str, Any]:
        ensure_lesson_writer(self.user)
        lesson = self._lesson(lesson_id)
        fields = data.model_fields_set
        if "weekday" in fields and data.weekday is not None:
            if lesson.kind != LessonKind.CONSTANT.value:
                raise HTTPException(
                    status_code=422,
                    detail="يوم الأسبوع للفقرات الثابتة فقط.",
                )
        for field in (
            "type",
            "address",
            "description",
            "reference",
            "minutes",
            "sort_order",
            "weekday",
            "is_active",
        ):
            if field in fields:
                setattr(lesson, field, getattr(data, field))
        if "is_active" in fields and data.is_active is False and lesson.kind == (
            LessonKind.CONSTANT.value
        ):
            self._drop_future_unassigned(lesson)
        self._commit_lessons(f"update lesson id={lesson_id}")
        return self._lesson_out(self._lesson(lesson_id))

    def delete_lesson(self, lesson_id: int) -> None:
        ensure_lesson_writer(self.user)
        lesson = self._lesson(lesson_id)
        assignment_ids = [
            row[0]
            for row in self.db.query(LessonAssign.id)
            .filter(LessonAssign.lesson_id == lesson.id)
            .all()
        ]
        has_missions = (
            self.db.query(Mission.id)
            .filter(Mission.lesson_assign_id.in_(assignment_ids or [-1]))
            .first()
            is not None
        )
        if has_missions:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="الفقرة عليها مهام خدام؛ شيل المهام الأول.",
            )
        if lesson.kind == LessonKind.CONSTANT.value and assignment_ids:
            raise HTTPException(
                status_code=422,
                detail="الفقرة الثابتة ليها توزيعات؛ عطّلها بدل الحذف.",
            )
        self.db.delete(lesson)
        commit(self.db, f"delete lesson id={lesson_id}")
