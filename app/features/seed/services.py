"""Idempotent demonstration data for one church.

The church is filled with a ready-to-try Sunday school: four classes, ten
servants spread over them, twenty boys (five per class) with their follow-up
groups, the last six Fridays of attendance, and this week's follow-ups.
Everything is looked up before it is written, so running it twice creates
nothing new.

Every account it creates logs in with ``DEMO_PASSWORD``.
"""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import HTTPException, status

from app.core.auth.security import get_password_hash
from app.core.data.base import BaseService
from app.core.data.common import commit
from app.features.attendance.models.attend import Attend
from app.features.church.models.church import Church
from app.features.follow_up.models.follow_up import FollowUp
from app.features.group.models.group import Group
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.models.enums import FollowEnum, GenderEnum, RoleEnum

#: Password of every login this endpoint creates.
DEMO_PASSWORD = "123456"

#: How many Fridays are recorded, counting back from today.
SESSIONS = 6

#: Five boys per class - twenty in all.
BOY_NAMES: dict[str, list[str]] = {
    "أولي ابتدائي": [
        "آدم أحمد محمود",
        "أمير محمد حسن",
        "أنطونيوس مينا عادل",
        "إبرام فادي جرجس",
        "باسم كريم سمير",
    ],
    "تانية ابتدائي": [
        "أبانوب عمرو جرجس",
        "أحمد مينا فايز",
        "إيليا رامي عادل",
        "بطرس فادي نجيب",
        "توني بيشوي عاطف",
    ],
    "تالتة ابتدائي": [
        "جورج بيتر نبيل",
        "حنا مينا عاطف",
        "زياد أحمد إبراهيم",
        "سيف يوسف سامح",
        "فارس عماد حمدي",
    ],
    "رابعة ابتدائي": [
        "كيرلس أشرف فخري",
        "مينا وائل صبري",
        "ملاك رامي عادل",
        "مارك تامر عاطف",
        "مايكل فادي سمير",
    ],
}

#: Ten servants over the four classes (3 + 3 + 2 + 2).
SERVANT_NAMES: dict[str, list[str]] = {
    "أولي ابتدائي": ["مينا فوزي عزيز", "بيشوي صبري حنا", "كريم مجدي سمير"],
    "تانية ابتدائي": ["أندرو نبيل شاكر", "رامي عاطف فؤاد", "شادي سمير حبيب"],
    "تالتة ابتدائي": ["بيتر ماجد فخري", "مايكل عادل صبري"],
    "رابعة ابتدائي": ["يوسف شريف حنا", "ديفيد أشرف نبيل"],
}

#: Session indexes (0 = oldest) a boy is away for. The last boy of every class
#: misses five of the six Fridays, so «المتكرر غيابهم» is never empty.
ABSENCE_PATTERN: dict[int, frozenset[int]] = {
    2: frozenset({3}),
    3: frozenset({0, 2, 4}),
    4: frozenset({0, 1, 2, 4, 5}),
}

#: Follow-up outcome and note, picked by position.
FOLLOW_PLAN: tuple[tuple[FollowEnum, str], ...] = (
    (FollowEnum.VISIT, "زيارة منزلية - الأسرة متعاونة"),
    (FollowEnum.CALL, "اتصال تليفوني - الحالة بخير"),
    (FollowEnum.WHATSAPP, "رسالة واتساب - تأكيد حضور الجمعة"),
    (FollowEnum.NO_ANSWER, "مفيش رد - محتاج متابعة"),
)


def _sessions(today: date, count: int) -> list[date]:
    """The last ``count`` Fridays up to today, oldest first."""
    day = today
    while day.weekday() != 4:  # Friday
        day -= timedelta(days=1)
    return [day - timedelta(weeks=step) for step in reversed(range(count))]


def _boy_phone(class_number: int, boy_index: int) -> str:
    return f"0111{class_number}{boy_index + 1:02d}0000"


def _servant_phone(class_number: int, servant_index: int) -> str:
    return f"0122{class_number}{servant_index + 1:02d}0000"


class SeedService(BaseService):
    """Create the demo church data, or bring an existing one up to date."""

    def seed(self) -> dict:
        if self.user.role != RoleEnum.SUPER_ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="فقط أدمن عام يقدر ينشئ بيانات التجربة.",
            )

        self.password_hash = get_password_hash(DEMO_PASSWORD)
        church = self._church()
        boy_role = self._role("BOY", "Boy / student member in a class")
        teacher_role = self._role("TEACHER", "Servant / teacher in a class")

        today = date.today()
        sessions = _sessions(today, SESSIONS)
        year_start = today.year if today.month >= 9 else today.year - 1
        counts = {
            "classes": 0,
            "servants": 0,
            "boys": 0,
            "persons": 0,
            "assignments": 0,
            "accounts": 0,
            "groups": 0,
            "attendance": 0,
            "follow_ups": 0,
        }

        for class_number, (class_name, boy_names) in enumerate(
            BOY_NAMES.items(), start=1
        ):
            class_record = self._class(church, class_name, year_start, counts)

            servants: list[tuple[UserAssignment, User]] = []
            for servant_index, servant_name in enumerate(
                SERVANT_NAMES[class_name]
            ):
                person, created = self._person(
                    church,
                    servant_name,
                    _servant_phone(class_number, servant_index),
                    gender=GenderEnum.MALE,
                )
                counts["persons"] += int(created)
                counts["servants"] += int(created)
                assignment, created = self._assignment(
                    church, person, teacher_role, class_record
                )
                counts["assignments"] += int(created)
                account, created = self._account(church, person, RoleEnum.TEACHER)
                counts["accounts"] += int(created)
                servants.append((assignment, account))

            for boy_index, boy_name in enumerate(boy_names):
                person, created = self._person(
                    church,
                    boy_name,
                    _boy_phone(class_number, boy_index),
                    gender=GenderEnum.MALE,
                    phone_2=f"0115{class_number}{boy_index + 1:02d}0000",
                    birth_date=date(
                        today.year - (6 + class_number),
                        1 + boy_index % 12,
                        1 + (boy_index * 5) % 28,
                    ),
                )
                counts["persons"] += int(created)
                counts["boys"] += int(created)
                assignment, created = self._assignment(
                    church, person, boy_role, class_record
                )
                counts["assignments"] += int(created)
                account, created = self._account(church, person, RoleEnum.USER)
                counts["accounts"] += int(created)

                servant_assignment, servant_account = servants[
                    boy_index % len(servants)
                ]
                counts["groups"] += int(
                    self._group(church, assignment, servant_assignment)
                )
                counts["attendance"] += self._attendance(
                    church,
                    class_record,
                    assignment,
                    servant_account,
                    sessions,
                    boy_index,
                )
                counts["follow_ups"] += self._follow_ups(
                    church,
                    class_record,
                    assignment,
                    servant_assignment,
                    servant_account,
                    today,
                    boy_index,
                    person,
                )

        commit(self.db, "demo seed")
        return {
            "ok": True,
            "message": "تم إنشاء بيانات التجربة.",
            "church": {"id": church.id, "name": church.name},
            "password": DEMO_PASSWORD,
            "sessions": [day.isoformat() for day in sessions],
            "counts": counts,
        }

    # --------------------------------------------------------------- lookups
    def _church(self) -> Church:
        church = (
            self.db.query(Church).filter(Church.is_active.is_(True)).order_by(Church.id).first()
        )
        if church is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="مفيش كنيسة متاحة في النظام.",
            )
        return church

    def _role(self, name: str, description: str) -> Role:
        role = self.db.query(Role).filter(Role.name == name).first()
        if role is None:
            role = Role(name=name, description=description)
            self.db.add(role)
            self.db.flush()
        return role

    def _class(
        self, church: Church, name: str, year_start: int, counts: dict
    ) -> SchoolClass:
        class_record = (
            self.db.query(SchoolClass)
            .filter(SchoolClass.church_id == church.id, SchoolClass.name == name)
            .first()
        )
        if class_record is None:
            class_record = SchoolClass(
                name=name,
                academic_year=f"{year_start}/{year_start + 1}",
                church_id=church.id,
            )
            self.db.add(class_record)
            self.db.flush()
            counts["classes"] += 1
        return class_record

    def _person(self, church: Church, full_name: str, phone: str, **fields) -> tuple[Person, bool]:
        person = (
            self.db.query(Person)
            .filter(Person.phone == phone, Person.church_id == church.id)
            .first()
        )
        if person is not None:
            return person, False
        person = Person(
            church_id=church.id,
            full_name=full_name,
            phone=phone,
            zone=church.region,
            address=church.address,
            latitude=30.1971163,
            longitude=31.3534442,
            **fields,
        )
        self.db.add(person)
        self.db.flush()
        return person, True

    def _assignment(
        self,
        church: Church,
        person: Person,
        role: Role,
        class_record: SchoolClass | None,
    ) -> tuple[UserAssignment, bool]:
        query = self.db.query(UserAssignment).filter(
            UserAssignment.person_id == person.id,
            UserAssignment.role_id == role.id,
            UserAssignment.church_id == church.id,
        )
        if class_record is None:
            query = query.filter(UserAssignment.class_id.is_(None))
        else:
            query = query.filter(UserAssignment.class_id == class_record.id)
        assignment = query.first()
        if assignment is not None:
            if not assignment.is_active:
                assignment.is_active = True
            return assignment, False
        assignment = UserAssignment(
            church_id=church.id,
            person_id=person.id,
            role_id=role.id,
            class_id=class_record.id if class_record is not None else None,
            is_active=True,
        )
        self.db.add(assignment)
        self.db.flush()
        return assignment, True

    def _account(
        self, church: Church, person: Person, role: RoleEnum
    ) -> tuple[User, bool]:
        user = self.db.query(User).filter(User.person_id == person.id).first()
        if user is None and person.phone:
            user = self.db.query(User).filter(User.phone == person.phone).first()
        if user is not None:
            if user.person_id is None:
                user.person_id = person.id
            return user, False
        user = User(
            phone=person.phone,
            password_hash=self.password_hash,
            role=role,
            church_id=church.id,
            person_id=person.id,
        )
        self.db.add(user)
        self.db.flush()
        return user, True

    def _group(
        self,
        church: Church,
        boy_assignment: UserAssignment,
        teacher_assignment: UserAssignment,
    ) -> bool:
        group = (
            self.db.query(Group)
            .filter(Group.boy_assignment_id == boy_assignment.id)
            .first()
        )
        if group is not None:
            if group.teacher_assignment_id != teacher_assignment.id:
                group.teacher_assignment_id = teacher_assignment.id
            return False
        self.db.add(
            Group(
                church_id=church.id,
                teacher_assignment_id=teacher_assignment.id,
                boy_assignment_id=boy_assignment.id,
            )
        )
        self.db.flush()
        return True

    def _attendance(
        self,
        church: Church,
        class_record: SchoolClass,
        assignment: UserAssignment,
        recorder: User,
        sessions: list[date],
        boy_index: int,
    ) -> int:
        """Ticked Fridays are written as rows; an absence keeps no row."""
        created = 0
        absent = ABSENCE_PATTERN.get(boy_index, frozenset())
        for session_index, session_day in enumerate(sessions):
            if session_index in absent:
                continue
            exists = (
                self.db.query(Attend)
                .filter(
                    Attend.user_assignment_id == assignment.id,
                    Attend.date == session_day,
                )
                .first()
            )
            if exists is not None:
                continue
            self.db.add(
                Attend(
                    church_id=church.id,
                    class_id=class_record.id,
                    user_assignment_id=assignment.id,
                    date=session_day,
                    present=True,
                    # TRUE or NULL only - demo rows follow the same rule as
                    # the API: a fact that did not happen is not stored.
                    liturgy=True if (boy_index + session_index) % 3 == 0 else None,
                    recorded_by=recorder.id,
                )
            )
            created += 1
        self.db.flush()
        return created

    def _follow_ups(
        self,
        church: Church,
        class_record: SchoolClass,
        boy_assignment: UserAssignment,
        teacher_assignment: UserAssignment,
        recorder: User,
        today: date,
        boy_index: int,
        person: Person,
    ) -> int:
        """One or two contacts, this week - enough to show done and still-to-do."""
        total = 2 if boy_index == 4 else 1
        created = 0
        last_visit: date | None = None
        for step in range(total):
            action_date = today - timedelta(days=1 + (boy_index * 2 + step) % 5)
            exists = (
                self.db.query(FollowUp)
                .filter(
                    FollowUp.boy_assignment_id == boy_assignment.id,
                    FollowUp.action_date == action_date,
                )
                .first()
            )
            outcome, note = FOLLOW_PLAN[(boy_index + step) % len(FOLLOW_PLAN)]
            if outcome is FollowEnum.VISIT:
                last_visit = max(last_visit or action_date, action_date)
            if exists is not None:
                continue
            self.db.add(
                FollowUp(
                    church_id=church.id,
                    class_id=class_record.id,
                    teacher_assignment_id=teacher_assignment.id,
                    boy_assignment_id=boy_assignment.id,
                    action_date=action_date,
                    status=outcome,
                    note=note,
                    recorded_by=recorder.id,
                )
            )
            created += 1
        if last_visit is not None and (
            person.last_visit_date is None or person.last_visit_date < last_visit
        ):
            person.last_visit_date = last_visit
        self.db.flush()
        return created
