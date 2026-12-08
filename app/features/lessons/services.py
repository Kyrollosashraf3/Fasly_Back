"""خدمة النظام الفصلي: مكتبة الفقرات، التوزيعات، المهام، والخطة.

كل استعلام داخل نطاق الكنيسة المختارة. التوزيعات الثابتة بتتولد تلقائيًا عند
قراءة الخطة (``ensure_constants``) وبتبقى idempotent بفضل القيد الفريد.
"""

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
    LessonAssign,
    LessonKind,
    Mission,
)
from app.features.lessons.schemas.lesson import (
    AssignCreateItem,
    AssignUpdate,
    LessonCreate,
    LessonUpdate,
)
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


class LessonService(BaseService):
    # ------------------------------------------------------------- هل أنا مين
    def church_id(self) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if selected is None:
                deny("اختار الكنيسة أولًا.")
            return int(selected)
        if self.user.church_id is None:
            deny("الحساب غير مرتبط بكنيسة.")
        return int(self.user.church_id)

    # -------------------------------------------------------------- lookups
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

    # --------------------------------------------------------------- shaping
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

    # ---------------------------------------------------------------- types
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

    # --------------------------------------------------------------- lessons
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

    # ----------------------------------------------------------- assignments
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

    # -------------------------------------------------------------- missions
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

    # ------------------------------------------------------------------ plan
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
        return [self._plan_item(row) for row in assignments]

    def _plan_item(self, assignment: LessonAssign) -> dict[str, Any]:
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

    # -------------------------------------------------------------- overview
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

    # --------------------------------------------------------------- missions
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
                }
            )
        return items

    # -------------------------------------------------------------- internals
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
