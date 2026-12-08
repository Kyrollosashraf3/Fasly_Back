import os
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.database import Base

# كل موديلات التطبيق مستوردة عشان الـ mappers تتربط ولو الجداول نفسها مش كلها
# بتتعمل في قاعدة الاختبار.
from app.features.attendance.models.attend import Attend  # noqa: F401
from app.features.church.models.church import Church
from app.features.follow_up.models.follow_up import FollowUp  # noqa: F401
from app.features.group.models.group import Group  # noqa: F401
from app.features.inventory.models.inventory import (  # noqa: F401
    InventoryCategory,
    InventoryIssue,
    InventoryIssueLine,
    InventoryItem,
    InventoryMovement,
    InventoryRequest,
    InventoryRequestLine,
)
from app.features.notification.models.notification_inbox import (  # noqa: F401
    NotificationInbox,
)
from app.features.notification.models.notification_log import (  # noqa: F401
    NotificationLog,
)
from app.features.notification.models.push_device import PushDevice  # noqa: F401
from app.features.person.models.person import Person  # noqa: F401
from app.features.subscription.models.subscription import Subscription  # noqa: F401
from app.features.task.models.task import Task  # noqa: F401
from app.features.task_value.models.task_value import TaskValue  # noqa: F401
from app.features.teacher_check.models.teacher_check import TeacherCheck  # noqa: F401
from app.features.team.models.team import Team  # noqa: F401
from app.features.team.models.team_assignment import TeamAssignment  # noqa: F401
from app.features.trip.models.trip import Trip  # noqa: F401
from app.features.trip.models.trip_assignment import TripAssignment  # noqa: F401
from app.features.trip_attendance.models.trip_attendance import (  # noqa: F401
    TripAttendance,
)
from app.features.visits.models import (  # noqa: F401
    Visit,
    VisitReq,
    VisitTimeSheet,
)
from app.features.lessons.models.lesson import (
    Lesson,
    LessonAssign,
    LessonKind,
    Mission,
)
from app.features.lessons.schemas.lesson import (
    AssignCreateItem,
    LessonCreate,
    LessonUpdate,
)
from app.features.lessons.services import (
    LessonService,
    ensure_constants,
    validate_plan_range,
)
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import RoleEnum


def next_weekday(weekday: int, start: date | None = None) -> date:
    """أول تاريخ بالـ ISO weekday المطلوب (الجمعة = 5) من ``start`` أو النهاردة."""
    start = start or date.today()
    return start + timedelta(days=(weekday - start.isoweekday()) % 7)


class LessonDomainTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        # persons فيه ARRAY خاص بـ Postgres؛ بنعمل نسخة SQLite بنفس الأعمدة اللي
        # الـ ORM بيقراها عشان join الخدام يشتغل في الاختبار.
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE persons ("
                    "id INTEGER PRIMARY KEY, church_id INTEGER, "
                    "full_name VARCHAR(255), gender VARCHAR(1), birth_date DATE, "
                    "phone VARCHAR(50), phone_2 VARCHAR(50), zone VARCHAR(255), "
                    "address TEXT, latitude FLOAT, longitude FLOAT, "
                    "father_name VARCHAR(255), national_id VARCHAR(20), skills TEXT, "
                    "last_visit_date DATE, note TEXT, issue_flag BOOLEAN, "
                    "created_at DATETIME, updated_at DATETIME)"
                )
            )
        Base.metadata.create_all(
            self.engine,
            tables=[
                Church.__table__,
                Role.__table__,
                SchoolClass.__table__,
                User.__table__,
                UserAssignment.__table__,
                Lesson.__table__,
                LessonAssign.__table__,
                Mission.__table__,
            ],
        )
        self.db = sessionmaker(bind=self.engine, autoflush=False)()
        self.church = Church(name="كنيسة الاختبار", is_active=True)
        self.other_church = Church(name="كنيسة تانية", is_active=True)
        self.db.add_all([self.church, self.other_church])
        self.db.flush()
        self.klass = SchoolClass(
            church_id=self.church.id, name="أولى", academic_year="2026"
        )
        self.other_class = SchoolClass(
            church_id=self.church.id, name="تانية", academic_year="2026"
        )
        self.db.add_all([self.klass, self.other_class])
        self.db.add_all(
            [
                Role(id=1, name="BOY"),
                Role(id=2, name="TEACHER"),
                Role(id=3, name="ADMIN"),
            ]
        )
        self.db.flush()
        self.super_user = SimpleNamespace(
            id=1,
            role=RoleEnum.SUPER_ADMIN,
            person_id=None,
            church_id=None,
            selected_church_id=self.church.id,
        )
        self._person_seq = 100

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    # ------------------------------------------------------------- helpers
    def _teacher(
        self,
        *,
        role_id: int = 2,
        class_id: int | None = None,
        church_id: int | None = None,
        active: bool = True,
    ) -> UserAssignment:
        self._person_seq += 1
        self.db.execute(
            text(
                "INSERT INTO persons (id, church_id, full_name, issue_flag) "
                "VALUES (:id, :church_id, :name, 0)"
            ),
            {
                "id": self._person_seq,
                "church_id": church_id or self.church.id,
                "name": f"خادم {self._person_seq}",
            },
        )
        assignment = UserAssignment(
            person_id=self._person_seq,
            church_id=church_id or self.church.id,
            role_id=role_id,
            class_id=class_id if class_id is not None else self.klass.id,
            is_active=active,
        )
        self.db.add(assignment)
        self.db.flush()
        return assignment

    def _constant(self) -> Lesson:
        lesson = Lesson(
            church_id=self.church.id,
            kind=LessonKind.CONSTANT.value,
            type="ترانيم",
            address="ترانيم الجمعة",
            minutes=10,
            sort_order=20,
            weekday=5,
            is_active=True,
            created_at=datetime(2020, 1, 1),
        )
        self.db.add(lesson)
        self.db.flush()
        return lesson

    def _dynamic(self, *, minutes: int | None = 10) -> tuple[Lesson, LessonAssign]:
        lesson = Lesson(
            church_id=self.church.id,
            kind=LessonKind.DYNAMIC.value,
            type="إنجيل",
            address="إنجيل متى 5",
            minutes=minutes,
            sort_order=100,
            is_active=True,
        )
        self.db.add(lesson)
        self.db.flush()
        assignment = LessonAssign(
            lesson_id=lesson.id,
            class_id=self.klass.id,
            date=next_weekday(5),
            minutes=minutes,
            sort_order=100,
        )
        self.db.add(assignment)
        self.db.flush()
        self.db.commit()
        return lesson, assignment

    # ---------------------------------------------------- constant generation
    def test_constant_generation_is_idempotent(self):
        self._constant()
        friday = next_weekday(5)
        for _ in range(2):
            ensure_constants(
                self.db,
                church_id=self.church.id,
                class_id=self.klass.id,
                date_from=friday,
                date_to=friday,
            )
            self.db.commit()
        rows = self.db.query(LessonAssign).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].date, friday)
        self.assertEqual(rows[0].minutes, 10)
        self.assertEqual(rows[0].sort_order, 20)
        self.assertFalse(rows[0].is_skipped)

    def test_skipped_constant_stays_skipped_after_regeneration(self):
        self._constant()
        friday = next_weekday(5)
        ensure_constants(
            self.db,
            church_id=self.church.id,
            class_id=self.klass.id,
            date_from=friday,
            date_to=friday,
        )
        self.db.commit()
        assignment = self.db.query(LessonAssign).one()
        assignment.is_skipped = True
        self.db.commit()

        ensure_constants(
            self.db,
            church_id=self.church.id,
            class_id=self.klass.id,
            date_from=friday,
            date_to=friday,
        )
        self.db.commit()

        rows = self.db.query(LessonAssign).all()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].is_skipped)

    def test_plan_range_is_limited_to_92_days(self):
        with self.assertRaises(HTTPException) as raised:
            validate_plan_range(date(2026, 1, 1), date(2026, 4, 30))
        self.assertEqual(raised.exception.status_code, 422)

    # ---------------------------------------------------------- once lesson
    def test_once_lesson_creates_assignments_and_missions_in_one_call(self):
        teacher = self._teacher()
        friday = next_weekday(5)
        service = LessonService(self.db, self.super_user)
        out = service.create_lesson(
            LessonCreate(
                kind=LessonKind.ONCE,
                type="توزيع هدايا",
                address="هدايا العيد",
                minutes=15,
                teacher_ids=[teacher.id],
                assignments=[AssignCreateItem(class_id=self.klass.id, date=friday)],
            )
        )
        self.assertEqual(len(out["assignments"]), 1)
        self.assertEqual(out["assignments"][0]["minutes"], 15)
        self.assertEqual(self.db.query(Lesson).count(), 1)
        self.assertEqual(self.db.query(LessonAssign).count(), 1)
        mission = self.db.query(Mission).one()
        self.assertEqual(mission.teacher_user_assign_id, teacher.id)

    def test_once_lesson_rules_reject_missing_assignments(self):
        with self.assertRaises(ValidationError):
            LessonCreate(
                kind=LessonKind.ONCE,
                type="توزيع هدايا",
                address="هدايا",
                minutes=10,
            )

    def test_constant_lesson_rejects_manual_assignments(self):
        with self.assertRaises(ValidationError):
            LessonCreate(
                kind=LessonKind.CONSTANT,
                type="ترانيم",
                address="ترانيم",
                assignments=[
                    AssignCreateItem(class_id=1, date=next_weekday(5))
                ],
            )

    def test_constant_lesson_defaults_to_friday_and_sort_zero(self):
        data = LessonCreate(kind=LessonKind.CONSTANT, type="ترانيم", address="ترانيم")
        self.assertEqual(data.weekday, 5)
        self.assertEqual(data.sort_order, 0)

    def test_dynamic_lesson_rejects_weekday(self):
        with self.assertRaises(ValidationError):
            LessonCreate(
                kind=LessonKind.DYNAMIC, type="إنجيل", address="متى", weekday=5
            )

    # ------------------------------------------------------------- missions
    def test_missions_are_replaced_not_appended(self):
        _, assignment = self._dynamic()
        first = self._teacher()
        second = self._teacher()
        third = self._teacher()
        service = LessonService(self.db, self.super_user)

        service.replace_missions(assignment.id, [first.id, second.id, third.id])
        self.assertEqual(self.db.query(Mission).count(), 3)

        service.replace_missions(assignment.id, [first.id, second.id])
        self.assertEqual(self.db.query(Mission).count(), 2)
        remaining = {
            mission.teacher_user_assign_id
            for mission in self.db.query(Mission).all()
        }
        self.assertNotIn(third.id, remaining)

    def test_boy_servant_from_other_class_or_inactive_is_rejected(self):
        _, assignment = self._dynamic()
        boy = self._teacher(role_id=1)
        outsider = self._teacher(class_id=self.other_class.id)
        inactive = self._teacher(active=False)
        service = LessonService(self.db, self.super_user)
        for teacher in (boy, outsider, inactive):
            with self.assertRaises(HTTPException) as raised:
                service.replace_missions(assignment.id, [teacher.id])
            self.assertEqual(raised.exception.status_code, 422)

    # -------------------------------------------------------- deactivation
    def test_deactivating_constant_drops_future_assignments_without_missions(self):
        lesson = self._constant()
        friday = next_weekday(5)
        ensure_constants(
            self.db,
            church_id=self.church.id,
            class_id=self.klass.id,
            date_from=friday,
            date_to=friday + timedelta(days=7),
        )
        self.db.commit()
        assignments = (
            self.db.query(LessonAssign).order_by(LessonAssign.date).all()
        )
        self.assertEqual(len(assignments), 2)
        teacher = self._teacher()
        service = LessonService(self.db, self.super_user)
        service.replace_missions(assignments[1].id, [teacher.id])

        past_date = date(2020, 1, 3)
        self.db.add(
            LessonAssign(
                lesson_id=lesson.id,
                class_id=self.klass.id,
                date=past_date,
                minutes=10,
                sort_order=20,
            )
        )
        self.db.commit()

        service.update_lesson(lesson.id, LessonUpdate(is_active=False))

        remaining = {
            row.date for row in self.db.query(LessonAssign).all()
        }
        self.assertIn(past_date, remaining)
        self.assertIn(assignments[1].date, remaining)
        self.assertNotIn(assignments[0].date, remaining)
        self.assertEqual(self.db.query(Mission).count(), 1)


if __name__ == "__main__":
    unittest.main()
