"""lessons: module-level helpers shared by every service mixin."""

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

logger = get_logger(__name__)
CAIRO = ZoneInfo("Africa/Cairo")
MAX_PLAN_DAYS = 92
DEFAULT_PLAN_DAYS = 28

def today() -> date:
    """النهاردة بتوقيت القاهرة - نفس مرجع الباك في باقي الموديولات."""
    return datetime.now(CAIRO).date()
def send_lessons_notification(
    church_id: int,
    user_ids: list[int],
    title: str,
    body: str,
    tag: str,
) -> None:
    """إشعار الخدام: رسالة في الجرس + push، وأي فشل هنا لا يفشل العملية."""
    db = SessionLocal()
    try:
        recipients = {
            user_id
            for (user_id,) in db.query(User.id)
            .filter(User.id.in_(sorted(set(user_ids)) or [-1]), User.church_id == church_id)
            .all()
        }
        if not recipients:
            return
        log = NotificationLog(
            church_id=church_id,
            kind="lessons",
            title=title,
            body=body,
            link="#/lessons",
            audience="servants",
        )
        db.add(log)
        db.flush()
        db.add_all(
            [
                NotificationInbox(
                    church_id=church_id,
                    user_id=user_id,
                    log_id=log.id,
                    kind="lessons",
                    title=title,
                    body=body,
                    link="#/lessons",
                )
                for user_id in recipients
            ]
        )
        db.commit()
        devices = (
            db.query(PushDevice)
            .filter(
                PushDevice.church_id == church_id,
                PushDevice.user_id.in_(recipients),
            )
            .all()
        )
        sent, failed = deliver(db, devices, title, body, link="#/lessons", tag=tag)
        log.sent, log.failed = sent, failed
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not send lessons notification")
    finally:
        db.close()
def validate_plan_range(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    """مدى الخطة: افتراضيًا أربعة أسابيع، وأقصاه 92 يومًا."""
    if date_from is None and date_to is None:
        date_from = today()
        date_to = date_from + timedelta(days=DEFAULT_PLAN_DAYS - 1)
    elif date_from is None:
        date_from = date_to - timedelta(days=DEFAULT_PLAN_DAYS - 1)
    elif date_to is None:
        date_to = date_from + timedelta(days=DEFAULT_PLAN_DAYS - 1)
    if date_from > date_to:
        raise HTTPException(
            status_code=422, detail="تاريخ البداية لا يمكن أن يكون بعد تاريخ النهاية."
        )
    if (date_to - date_from).days + 1 > MAX_PLAN_DAYS:
        raise HTTPException(
            status_code=422, detail=f"أقصى مدى للخطة {MAX_PLAN_DAYS} يومًا."
        )
    return date_from, date_to
def ensure_constants(
    db: Session,
    *,
    church_id: int,
    class_id: int,
    date_from: date,
    date_to: date,
) -> None:
    """يولّد توزيعات الفقرات الثابتة في المدى (idempotent).

    لكل فقرة ثابتة نشطة في الكنيسة، ولكل تاريخ في المدى يطابق ``weekday``
    وليس قبل تاريخ إنشاء الفقرة، بضيف توزيع لو مش موجود. القيد الفريد
    ``(lesson_id, class_id, date)`` بيمنع التكرار حتى مع طلبين متزامنين،
    و``ON CONFLICT DO NOTHING`` على Postgres بتخلي الطلب التاني يعدي بهدوء.
    """
    if date_from > date_to:
        return
    lessons = (
        db.query(Lesson)
        .filter(
            Lesson.church_id == church_id,
            Lesson.kind == LessonKind.CONSTANT.value,
            Lesson.is_active.is_(True),
        )
        .all()
    )
    if not lessons:
        return

    existing = {
        (lesson_id, day)
        for lesson_id, day in db.query(LessonAssign.lesson_id, LessonAssign.date)
        .filter(
            LessonAssign.class_id == class_id,
            LessonAssign.date >= date_from,
            LessonAssign.date <= date_to,
        )
        .all()
    }

    rows: list[dict[str, Any]] = []
    for lesson in lessons:
        if lesson.weekday is None:
            continue
        created_on = (
            lesson.created_at.date()
            if isinstance(lesson.created_at, datetime)
            else today()
        )
        cursor = max(date_from, created_on)
        cursor += timedelta(days=(int(lesson.weekday) - cursor.isoweekday()) % 7)
        while cursor <= date_to:
            if (lesson.id, cursor) not in existing:
                rows.append(
                    {
                        "lesson_id": lesson.id,
                        "class_id": class_id,
                        "date": cursor,
                        "minutes": lesson.minutes,
                        "sort_order": lesson.sort_order,
                        "is_skipped": False,
                        "created_by": None,
                    }
                )
                existing.add((lesson.id, cursor))
            cursor += timedelta(days=7)

    if not rows:
        return

    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        db.execute(
            pg_insert(LessonAssign.__table__)
            .values(rows)
            .on_conflict_do_nothing(
                index_elements=["lesson_id", "class_id", "date"]
            )
        )
    else:
        for row in rows:
            db.add(LessonAssign(**row))
    db.flush()
