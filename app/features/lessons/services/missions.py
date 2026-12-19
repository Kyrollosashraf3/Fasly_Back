"""lessons: missions service methods."""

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

class LessonMissionsMixin:
    def list_missions(
        self,
        assign_id: int | None,
        teacher_id: int | None,
        class_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict[str, Any]]:
        church_id = self.church_id()
        date_from, date_to = validate_plan_range(date_from, date_to)
        roles = effective_role_enums(self.user)
        is_reader = is_unrestricted(self.user) or bool(
            roles & {RoleEnum.ABONA, RoleEnum.GENERAL_ADMIN, RoleEnum.ADMIN}
        )
        if not is_reader:
            deny("قائمة المهام متاحة للأمناء فقط.")
        query = (
            self.db.query(Mission)
            .join(LessonAssign, LessonAssign.id == Mission.lesson_assign_id)
            .join(Lesson, Lesson.id == LessonAssign.lesson_id)
            .options(
                joinedload(Mission.teacher).joinedload(UserAssignment.person),
                joinedload(Mission.assign_).joinedload(LessonAssign.class_),
                joinedload(Mission.assign_).joinedload(LessonAssign.lesson),
            )
            .filter(
                Lesson.church_id == church_id,
                LessonAssign.date >= date_from,
                LessonAssign.date <= date_to,
            )
        )
        if not is_unrestricted(self.user) and RoleEnum.ABONA not in roles:
            if class_id is not None:
                ensure_class_planner(self.db, self.user, class_id)
            else:
                query = query.filter(
                    LessonAssign.class_id.in_(my_class_ids(self.db, self.user) or [-1])
                )
        if assign_id is not None:
            query = query.filter(Mission.lesson_assign_id == assign_id)
        if teacher_id is not None:
            query = query.filter(Mission.teacher_user_assign_id == teacher_id)
        if class_id is not None:
            query = query.filter(LessonAssign.class_id == class_id)
        rows = query.order_by(
            LessonAssign.date, LessonAssign.sort_order, Mission.id
        ).all()
        return [
            {
                "id": mission.id,
                "assign_id": mission.lesson_assign_id,
                "teacher_id": mission.teacher_user_assign_id,
                "teacher_name": (
                    mission.teacher.person.full_name
                    if mission.teacher is not None
                    and mission.teacher.person is not None
                    else None
                ),
                "class_id": mission.assign_.class_id,
                "class_name": (
                    mission.assign_.class_.name
                    if mission.assign_.class_ is not None
                    else None
                ),
                "date": mission.assign_.date,
                "kind": mission.assign_.lesson.kind,
                "type": mission.assign_.lesson.type,
                "address": mission.assign_.lesson.address,
            }
            for mission in rows
        ]

    def my_missions(
        self, date_from: date | None, date_to: date | None
    ) -> list[dict[str, Any]]:
        roles = effective_role_enums(self.user)
        if RoleEnum.USER in roles and not (
            roles
            & {
                RoleEnum.TEACHER,
                RoleEnum.ADMIN,
                RoleEnum.GENERAL_ADMIN,
                RoleEnum.ABONA,
                RoleEnum.SUPER_ADMIN,
            }
        ):
            deny("مهامي متاحة للخدام فقط.")
        date_from, date_to = validate_plan_range(date_from, date_to)
        assignment_ids = [
            assignment.id
            for assignment in user_active_assignments(self.db, self.user)
            if assignment.role is not None and assignment.role.name != "BOY"
        ]
        if not assignment_ids:
            return []
        church_id = self.church_id()
        rows = (
            self.db.query(Mission)
            .join(LessonAssign, LessonAssign.id == Mission.lesson_assign_id)
            .join(Lesson, Lesson.id == LessonAssign.lesson_id)
            .options(
                joinedload(Mission.assign_).joinedload(LessonAssign.lesson),
                joinedload(Mission.assign_).joinedload(LessonAssign.class_),
                joinedload(Mission.assign_)
                .joinedload(LessonAssign.missions)
                .joinedload(Mission.teacher)
                .joinedload(UserAssignment.person),
            )
            .filter(
                Mission.teacher_user_assign_id.in_(assignment_ids),
                Lesson.church_id == church_id,
                LessonAssign.is_skipped.is_(False),
                LessonAssign.date >= date_from,
                LessonAssign.date <= date_to,
            )
            .order_by(
                LessonAssign.date, LessonAssign.sort_order, LessonAssign.id, Mission.id
            )
            .all()
        )
        files_by_assign = self._files_by_assign(
            [mission.assign_.id for mission in rows]
        )
        seen: set[int] = set()
        items: list[dict[str, Any]] = []
        for mission in rows:
            if mission.id in seen:
                continue
            seen.add(mission.id)
            assignment = mission.assign_
            co_servants = [
                other.teacher.person.full_name
                for other in assignment.missions
                if other.id != mission.id
                and other.teacher is not None
                and other.teacher.person is not None
            ]
            items.append(
                {
                    "mission_id": mission.id,
                    "assign_id": assignment.id,
                    "date": assignment.date,
                    "class_id": assignment.class_id,
                    "class_name": (
                        assignment.class_.name if assignment.class_ else None
                    ),
                    "kind": assignment.lesson.kind,
                    "type": assignment.lesson.type,
                    "address": assignment.lesson.address,
                    "minutes": assignment.minutes,
                    "co_servants": co_servants,
                    "files": files_by_assign.get(assignment.id, []),
                }
            )
        return items
