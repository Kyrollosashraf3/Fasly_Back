"""lessons: plan service methods."""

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

class LessonPlanMixin:
    def plan(
        self,
        class_id: int,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict[str, Any]]:
        self._class(class_id)
        can_see_class_plan(self.db, self.user, class_id)
        date_from, date_to = validate_plan_range(date_from, date_to)
        ensure_constants(
            self.db,
            church_id=self.church_id(),
            class_id=class_id,
            date_from=date_from,
            date_to=date_to,
        )
        self._commit_lessons(f"plan class={class_id}")
        assignments = (
            self.db.query(LessonAssign)
            .options(
                joinedload(LessonAssign.lesson),
                joinedload(LessonAssign.class_),
                joinedload(LessonAssign.creator),
                joinedload(LessonAssign.missions)
                .joinedload(Mission.teacher)
                .joinedload(UserAssignment.person),
            )
            .filter(
                LessonAssign.class_id == class_id,
                LessonAssign.date >= date_from,
                LessonAssign.date <= date_to,
            )
            .order_by(
                LessonAssign.date, LessonAssign.sort_order, LessonAssign.id
            )
            .all()
        )
        files_by_assign = self._files_by_assign([row.id for row in assignments])
        return [
            self._plan_item(row, files_by_assign.get(row.id, []))
            for row in assignments
        ]

    def _plan_item(
        self, assignment: LessonAssign, files: list[Image] | None = None
    ) -> dict[str, Any]:
        lesson = assignment.lesson
        missions = self._missions_out(assignment)
        return {
            "assign_id": assignment.id,
            "lesson_id": lesson.id,
            "kind": lesson.kind,
            "type": lesson.type,
            "address": lesson.address,
            "description": lesson.description,
            "reference": lesson.reference,
            "date": assignment.date,
            "minutes": assignment.minutes,
            "sort_order": assignment.sort_order,
            "is_skipped": bool(assignment.is_skipped),
            "is_active": bool(lesson.is_active),
            "missions": missions,
            "needs_servants": (not missions) and (not assignment.is_skipped),
            "created_by_name": (
                assignment.creator.display_name if assignment.creator else None
            ),
            "files": list(files or []),
        }

    def reorder(
        self, class_id: int, action_date: date, ordered_ids: list[int]
    ) -> list[dict[str, Any]]:
        self._class(class_id)
        ensure_class_planner(self.db, self.user, class_id)
        ids = [
            row[0]
            for row in self.db.query(LessonAssign.id)
            .filter(
                LessonAssign.class_id == class_id,
                LessonAssign.date == action_date,
            )
            .all()
        ]
        if sorted(ids) != sorted(set(ordered_ids)) or len(ids) != len(ordered_ids):
            raise HTTPException(
                status_code=422,
                detail="الترتيب لازم يشمل كل توزيعات اليوم ده للفصل.",
            )
        for index, assign_id in enumerate(ordered_ids):
            self.db.query(LessonAssign).filter(LessonAssign.id == assign_id).update(
                {LessonAssign.sort_order: (index + 1) * 10},
                synchronize_session=False,
            )
        self._commit_lessons(f"reorder class={class_id} date={action_date}")
        return self.plan(class_id, action_date, action_date)

    def overview(
        self, date_from: date | None, date_to: date | None
    ) -> list[dict[str, Any]]:
        church_id = self.church_id()
        date_from, date_to = validate_plan_range(date_from, date_to)
        roles = effective_role_enums(self.user)
        if is_unrestricted(self.user):
            class_rows = (
                self.db.query(SchoolClass.id, SchoolClass.name)
                .filter(SchoolClass.church_id == church_id)
                .order_by(SchoolClass.name)
                .all()
            )
        elif RoleEnum.ABONA in roles:
            class_rows = (
                self.db.query(SchoolClass.id, SchoolClass.name)
                .filter(SchoolClass.church_id == church_id)
                .order_by(SchoolClass.name)
                .all()
            )
        elif RoleEnum.GENERAL_ADMIN in roles:
            managed = self.user.managed_class_ids or []
            class_rows = (
                self.db.query(SchoolClass.id, SchoolClass.name)
                .filter(
                    SchoolClass.church_id == church_id,
                    SchoolClass.id.in_(managed or [-1]),
                )
                .order_by(SchoolClass.name)
                .all()
            )
        else:
            deny("نظرة المراحل متاحة لأمين المرحلة أو أبونا.")

        for class_id, _ in class_rows:
            ensure_constants(
                self.db,
                church_id=church_id,
                class_id=class_id,
                date_from=date_from,
                date_to=date_to,
            )
        self._commit_lessons("plan overview")

        class_ids = [row[0] for row in class_rows]
        assignments = (
            self.db.query(LessonAssign)
            .options(joinedload(LessonAssign.missions))
            .filter(
                LessonAssign.class_id.in_(class_ids or [-1]),
                LessonAssign.date >= date_from,
                LessonAssign.date <= date_to,
            )
            .all()
        )
        segments: dict[int, int] = {class_id: 0 for class_id in class_ids}
        without: dict[int, int] = {class_id: 0 for class_id in class_ids}
        for assignment in assignments:
            if assignment.is_skipped:
                continue
            segments[assignment.class_id] += 1
            if not assignment.missions:
                without[assignment.class_id] += 1
        return [
            {
                "class_id": class_id,
                "class_name": name,
                "segments": segments[class_id],
                "without_servants": without[class_id],
            }
            for class_id, name in class_rows
        ]
