"""Idempotent demonstration data for two isolated churches."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import HTTPException, status

from app.core.auth.security import get_password_hash
from app.core.data.base import BaseService
from app.features.attendance.models.attend import Attend
from app.features.boy.models.boy import Boy
from app.features.church.models.church import Church
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.models.enums import (
    FollowEnum,
    GenderEnum,
    RoleEnum,
    SubscriptionTypeEnum,
)
from app.features.follow_up.models.follow_up import FollowUp
from app.features.group.models.group import Group
from app.features.school_class.models.school_class import SchoolClass
from app.features.subscription.models.subscription import Subscription
from app.features.task.models.task import Task
from app.features.task_value.models.task_value import TaskValue
from app.features.teacher.models.teacher import Teacher
from app.features.trip.models.trip import Trip
from app.features.trip_attendance.models.trip_attendance import TripAttendance
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment


BOY_NAMES = {
    "أولي ابتدائي": [
        "آدم أحمد محمود", "أمير محمد حسن", "أنطونيوس مينا عادل", "إبرام فادي جرجس",
        "باسم كريم سمير", "بيشوي رامي فوزي", "جورج بيتر نبيل", "حنا مينا عاطف",
        "زياد أحمد إبراهيم", "سيف يوسف سامح", "فارس عماد حمدي", "كيرلس أشرف فخري",
        "مينا وائل صبري", "ملاك رامي عادل", "مارك تامر عاطف", "مايكل فادي سمير",
        "يوسف شادي مجدي", "ياسين خالد محمود", "رامي بيشوي نادر", "عمر هاني فؤاد",
    ],
    "تانية ابتدائي": [
        "أبانوب عمرو جرجس", "أحمد مينا فايز", "إيليا رامي عادل", "بطرس فادي نجيب",
        "توني بيشوي عاطف", "جوزيف كريم حنا", "حازم شريف محمود", "دانيال مينا مجدي",
        "رؤوف سامح فؤاد", "سامي بيتر جرجس", "شادي أحمد ناصر", "فادي رامي حبيب",
        "فيلوباتير مينا عادل", "كريم وائل يوسف", "لوقا عادل جرجس", "مينا نبيل فخري",
        "ميناوي بيشوي سامح", "نعيم عماد مكرم", "هاني تامر جاد", "يوسف رامي صبحي",
    ],
}


class SeedService(BaseService):
    def seed(self) -> dict:
        if self.user.role != RoleEnum.SUPER_ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="فقط أدمن عام يقدر ينشئ بيانات التجربة.",
            )

        password_hash = get_password_hash("123456")
        today = date.today()
        boy_role = self.db.query(Role).filter(Role.name == "BOY").first()
        if boy_role is None:
            boy_role = Role(name="BOY")
            self.db.add(boy_role)
            self.db.flush()
        teacher_role = self.db.query(Role).filter(Role.name == "TEACHER").first()
        if teacher_role is None:
            teacher_role = Role(name="TEACHER")
            self.db.add(teacher_role)
            self.db.flush()
        abona_role = self.db.query(Role).filter(Role.name == "ABONA").first()
        if abona_role is None:
            abona_role = Role(name="ABONA", description="Church amin")
            self.db.add(abona_role)
            self.db.flush()
        counts = {
            "churches": 0,
            "classes": 0,
            "teachers": 0,
            "boys": 0,
            "persons": 0,
            "assignments": 0,
            "users": 0,
            "groups": 0,
            "followups": 0,
            "attendance": 0,
            "trips": 0,
            "subscriptions": 0,
            "tasks": 0,
            "task_values": 0,
            "trip_attendance": 0,
        }

        tenant_specs = [
            {
                "name": "كنيسة الشهيد مارجرجس",
                "region": "القاهرة",
                "address": "القاهرة الجديدة",
                "phone": "01000000001",
                "church_code": "1",
                "coords": (30.1971163, 31.3534442),
            },
            {
                "name": "كنيسة القديس العظيم مرقس",
                "region": "القاهرة",
                "address": "القاهرة الجديدة",
                "phone": "01000000002",
                "church_code": "2",
                "coords": (30.1971163, 31.3534442),
            },
        ]

        for church_index, spec in enumerate(tenant_specs):
            church = (
                self.db.query(Church)
                .filter(Church.name == spec["name"])
                .first()
            )
            if church is None:
                church = Church(
                    name=spec["name"],
                    region=spec["region"],
                    address=spec["address"],
                    phone=spec["phone"],
                    is_active=True,
                )
                self.db.add(church)
                self.db.flush()
                counts["churches"] += 1

            abona_phone = f"01000000{spec['church_code']}00"
            abona = self.db.query(Teacher).filter(
                Teacher.phone == abona_phone,
                Teacher.church_id == church.id,
            ).first()
            if abona is None:
                abona = Teacher(
                    teacher_name=f"أبونا كنيسة {church_index + 1}",
                    phone=abona_phone,
                    class_id=None,
                    church_id=church.id,
                    zone=spec["region"],
                    address=spec["address"],
                )
                self.db.add(abona)
                self.db.flush()
                counts["teachers"] += 1
            abona_person = (
                self.db.query(Person).filter(Person.phone == abona_phone).first()
            )
            if abona_person is None:
                abona_person = Person(
                    church_id=church.id,
                    full_name=abona.teacher_name,
                    phone=abona_phone,
                    zone=spec["region"],
                    address=spec["address"],
                )
                self.db.add(abona_person)
                self.db.flush()
                counts["persons"] += 1
            abona_assignment = (
                self.db.query(UserAssignment)
                .filter(
                    UserAssignment.person_id == abona_person.id,
                    UserAssignment.role_id == abona_role.id,
                    UserAssignment.church_id == church.id,
                    UserAssignment.class_id.is_(None),
                )
                .first()
            )
            if abona_assignment is None:
                abona_assignment = UserAssignment(
                    church_id=church.id,
                    person_id=abona_person.id,
                    role_id=abona_role.id,
                    class_id=None,
                    is_active=True,
                )
                self.db.add(abona_assignment)
                self.db.flush()
                counts["assignments"] += 1
            elif not abona_assignment.is_active:
                abona_assignment.is_active = True
            abona_user = self.db.query(User).filter(User.phone == abona_phone).first()
            if abona_user is None:
                abona_user = User(
                    phone=abona_phone,
                    password_hash=password_hash,
                    role=RoleEnum.ABONA,
                    church_id=church.id,
                    teacher_id=abona.id,
                    person_id=abona_person.id,
                )
                self.db.add(abona_user)
                self.db.flush()
                counts["users"] += 1
            elif abona_user.person_id is None:
                abona_user.person_id = abona_person.id

            class_specs = [
                ("أولي ابتدائي", today.year if today.month >= 9 else today.year - 1),
                ("تانية ابتدائي", today.year if today.month >= 9 else today.year - 1),
            ]
            for class_index, (class_name, year_start) in enumerate(class_specs):
                class_record = (
                    self.db.query(SchoolClass)
                    .filter(
                        SchoolClass.church_id == church.id,
                        SchoolClass.name == class_name,
                    )
                    .first()
                )
                if class_record is None:
                    class_record = SchoolClass(
                        name=class_name,
                        academic_year=f"{year_start}/{year_start + 1}",
                        church_id=church.id,
                    )
                    self.db.add(class_record)
                    self.db.flush()
                    counts["classes"] += 1

                teachers = []
                teacher_users = []
                teacher_assignments: dict[int, int] = {}
                for servant_index in range(2):
                    teacher_phone = (
                        f"0109{church_index + 1}{class_index + 1}"
                        f"{servant_index + 1}0000"
                    )
                    teacher = (
                        self.db.query(Teacher)
                        .filter(
                            Teacher.phone == teacher_phone,
                            Teacher.church_id == church.id,
                        )
                        .first()
                    )
                    if teacher is None:
                        teacher = Teacher(
                            teacher_name=(
                                f"{'مينا' if servant_index == 0 else 'بيشوي'} "
                                f"{'فوزي' if church_index == 0 else 'عادل'} "
                                f"{servant_index + 1}"
                            ),
                            phone=teacher_phone,
                            class_id=class_record.id,
                            church_id=church.id,
                            zone=spec["region"],
                            address=spec["address"],
                            latitude=spec["coords"][0] + 0.0002 * (servant_index + 1),
                            longitude=spec["coords"][1] + 0.0002 * (servant_index + 1),
                        )
                        self.db.add(teacher)
                        self.db.flush()
                        counts["teachers"] += 1

                    teacher_person = (
                        self.db.query(Person)
                        .filter(
                            Person.phone == teacher_phone,
                            Person.church_id == church.id,
                        )
                        .first()
                    )
                    if teacher_person is None:
                        teacher_person = Person(
                            church_id=church.id,
                            full_name=teacher.teacher_name,
                            phone=teacher_phone,
                            zone=teacher.zone,
                            address=teacher.address,
                            latitude=teacher.latitude,
                            longitude=teacher.longitude,
                        )
                        self.db.add(teacher_person)
                        self.db.flush()
                        counts["persons"] += 1

                    teacher_assignment = (
                        self.db.query(UserAssignment)
                        .filter(
                            UserAssignment.person_id == teacher_person.id,
                            UserAssignment.role_id == teacher_role.id,
                            UserAssignment.church_id == church.id,
                            UserAssignment.class_id == class_record.id,
                        )
                        .first()
                    )
                    if teacher_assignment is None:
                        teacher_assignment = UserAssignment(
                            church_id=church.id,
                            person_id=teacher_person.id,
                            role_id=teacher_role.id,
                            class_id=class_record.id,
                            is_active=True,
                        )
                        self.db.add(teacher_assignment)
                        self.db.flush()
                        counts["assignments"] += 1
                    teacher_assignments[teacher.id] = teacher_assignment.id

                    teacher_user = (
                        self.db.query(User).filter(User.phone == teacher_phone).first()
                    )
                    if teacher_user is None:
                        teacher_user = User(
                            phone=teacher_phone,
                            password_hash=password_hash,
                            role=RoleEnum.TEACHER,
                            church_id=church.id,
                            teacher_id=teacher.id,
                            person_id=teacher_person.id,
                        )
                        self.db.add(teacher_user)
                        self.db.flush()
                        counts["users"] += 1
                    elif teacher_user.person_id is None:
                        teacher_user.person_id = teacher_person.id
                    teachers.append(teacher)
                    teacher_users.append(teacher_user)

                demo_boys = []
                boy_assignments: dict[int, int] = {}
                for boy_index, boy_name in enumerate(BOY_NAMES[class_name]):
                    group_index = boy_index // 10
                    boy = (
                        self.db.query(Boy)
                        .filter(
                            Boy.boy_name == boy_name,
                            Boy.church_id == church.id,
                            Boy.class_id == class_record.id,
                        )
                        .first()
                    )
                    if boy is None:
                        boy = Boy(
                            boy_name=boy_name,
                            gender=GenderEnum.MALE,
                            birth_date=date(2019 - class_index, 4, 1 + boy_index % 28),
                            phone=f"011{church_index + 1}{class_index + 1}{boy_index + 1:06d}",
                            phone_2=f"012{church_index + 1}{class_index + 1}{boy_index + 1:06d}",
                            zone=spec["region"],
                            address=f"شارع التسعين، القاهرة الجديدة، عمارة {boy_index + 1}",
                            latitude=spec["coords"][0] + 0.00012 * ((boy_index % 5) - 2),
                            longitude=spec["coords"][1] + 0.00012 * ((boy_index // 5) - 1.5),
                            class_id=class_record.id,
                            church_id=church.id,
                            issue_flag=boy_index == 2,
                        )
                        self.db.add(boy)
                        self.db.flush()
                        counts["boys"] += 1
                    demo_boys.append(boy)

                    person = (
                        self.db.query(Person)
                        .filter(
                            Person.phone == boy.phone,
                            Person.church_id == church.id,
                        )
                        .first()
                    )
                    if person is None:
                        person = Person(
                            church_id=church.id,
                            full_name=boy.boy_name,
                            gender=boy.gender,
                            birth_date=boy.birth_date,
                            phone=boy.phone,
                            phone_2=boy.phone_2,
                            zone=boy.zone,
                            address=boy.address,
                            latitude=boy.latitude,
                            longitude=boy.longitude,
                            issue_flag=boy.issue_flag,
                        )
                        self.db.add(person)
                        self.db.flush()
                        counts["persons"] += 1

                    assignment = (
                        self.db.query(UserAssignment)
                        .filter(
                            UserAssignment.person_id == person.id,
                            UserAssignment.role_id == boy_role.id,
                            UserAssignment.church_id == church.id,
                            UserAssignment.class_id == class_record.id,
                        )
                        .first()
                    )
                    if assignment is None:
                        assignment = UserAssignment(
                            church_id=church.id,
                            person_id=person.id,
                            role_id=boy_role.id,
                            class_id=class_record.id,
                            is_active=True,
                        )
                        self.db.add(assignment)
                        self.db.flush()
                        counts["assignments"] += 1
                    boy_assignments[boy.id] = assignment.id

                    teacher_assignment_id = teacher_assignments.get(
                        teachers[group_index].id
                    )
                    groups = (
                        self.db.query(Group)
                        .filter(Group.boy_assignment_id == assignment.id)
                        .all()
                    )
                    if (
                        teacher_assignment_id is None
                        or len(groups) != 1
                        or groups[0].teacher_assignment_id != teacher_assignment_id
                    ):
                        self.db.query(Group).filter(
                            Group.boy_assignment_id == assignment.id
                        ).delete(synchronize_session=False)
                        self.db.add(Group(
                            church_id=church.id,
                            teacher_assignment_id=teacher_assignment_id,
                            boy_assignment_id=assignment.id,
                            teacher_id=teachers[group_index].id,
                            boy_id=boy.id,
                        ))
                        counts["groups"] += 1

                    boy_phone = boy.phone
                    boy_user = self.db.query(User).filter(User.phone == boy_phone).first()
                    if boy_user is None:
                        self.db.add(User(
                            phone=boy_phone,
                            password_hash=password_hash,
                            role=RoleEnum.USER,
                            church_id=church.id,
                            boy_id=boy.id,
                            person_id=person.id,
                        ))
                        counts["users"] += 1
                    elif boy_user.person_id is None:
                        boy_user.person_id = person.id

                    for day_offset in (0, -7, -14):
                        action_date = today + timedelta(days=day_offset)
                        attend = (
                            self.db.query(Attend)
                            .filter(
                                Attend.user_assignment_id == assignment.id,
                                Attend.date == action_date,
                            )
                            .first()
                        )
                        if attend is None:
                            self.db.add(Attend(
                                church_id=church.id,
                                class_id=class_record.id,
                                user_assignment_id=assignment.id,
                                date=action_date,
                                present=boy_index != 2,
                                liturgy=boy_index == 0,
                                recorded_by=teacher_users[group_index].id,
                            ))
                            counts["attendance"] += 1

                    followup_date = today - timedelta(days=7 - boy_index)
                    boy_assignment_id = boy_assignments.get(boy.id)
                    visitor_assignment_id = teacher_assignments.get(
                        teachers[group_index].id
                    )
                    if boy_assignment_id and visitor_assignment_id:
                        followup = (
                            self.db.query(FollowUp)
                            .filter(
                                FollowUp.boy_assignment_id == boy_assignment_id,
                                FollowUp.action_date == followup_date,
                            )
                            .first()
                        )
                        if followup is None:
                            self.db.add(FollowUp(
                                church_id=church.id,
                                class_id=class_record.id,
                                teacher_assignment_id=visitor_assignment_id,
                                boy_assignment_id=boy_assignment_id,
                                action_date=followup_date,
                                status=(
                                    FollowEnum.VISIT
                                    if boy_index != 1
                                    else FollowEnum.CALL
                                ),
                                note="افتقاد تجريبي",
                                recorded_by=teacher_users[group_index].id,
                            ))
                            counts["followups"] += 1

                trip = (
                    self.db.query(Trip)
                    .filter(Trip.name == f"رحلة فصل {class_name}", Trip.church_id == church.id)
                    .first()
                )
                if trip is None:
                    trip = Trip(
                        name=f"رحلة فصل {class_name}",
                        cost=300,
                        class_id=class_record.id,
                        church_id=church.id,
                        created_at=today,
                        status="active",
                        recorded_by=teacher_users[0].id,
                    )
                    self.db.add(trip)
                    self.db.flush()
                    counts["trips"] += 1

                boys = demo_boys
                for boy_index, boy in enumerate(boys):
                    group_index = boy_index // 10
                    existing_subscription = (
                        self.db.query(Subscription)
                        .filter(
                            Subscription.trip_id == trip.id,
                            Subscription.boy_id == boy.id,
                            Subscription.type == SubscriptionTypeEnum.CHARGE,
                        )
                        .first()
                    )
                    if existing_subscription is None:
                        self.db.add(Subscription(
                            church_id=church.id,
                            boy_id=boy.id,
                            trip_id=trip.id,
                            type=SubscriptionTypeEnum.CHARGE,
                            value=100,
                            date=today,
                            created_by=teacher_users[group_index].id,
                            note="دفعة تجريبية",
                        ))
                        counts["subscriptions"] += 1
                    existing_trip_attendance = (
                        self.db.query(TripAttendance)
                        .filter(
                            TripAttendance.trip_id == trip.id,
                            TripAttendance.boy_id == boy.id,
                        )
                        .first()
                    )
                    if existing_trip_attendance is None:
                        self.db.add(TripAttendance(
                            church_id=church.id,
                            trip_id=trip.id,
                            boy_id=boy.id,
                            teacher_id=teachers[group_index].id,
                            attend_flag=True,
                        ))
                        counts["trip_attendance"] += 1

                task = (
                    self.db.query(Task)
                    .filter(Task.task_name == f"حفظ أناشيد {class_name}", Task.church_id == church.id)
                    .first()
                )
                if task is None:
                    task = Task(
                        task_name=f"حفظ أناشيد {class_name}",
                        value=25,
                        class_id=class_record.id,
                        church_id=church.id,
                        created_at=today,
                        status="active",
                    )
                    self.db.add(task)
                    self.db.flush()
                    counts["tasks"] += 1

                for boy_index, boy in enumerate(boys):
                    boy_assignment_id = boy_assignments.get(boy.id)
                    if boy_assignment_id is None:
                        continue
                    task_value = (
                        self.db.query(TaskValue)
                        .filter(
                            TaskValue.task_id == task.id,
                            TaskValue.boy_assignment_id == boy_assignment_id,
                        )
                        .first()
                    )
                    if task_value is None:
                        self.db.add(TaskValue(
                            church_id=church.id,
                            class_id=class_record.id,
                            task_id=task.id,
                            boy_assignment_id=boy_assignment_id,
                            action_date=today,
                            received=True,
                            created_by=teachers[boy_index // 10].id,
                        ))
                        counts["task_values"] += 1

        self.db.commit()
        return {"ok": True, "message": "تم إنشاء بيانات التجربة لكل الكنائس.", "counts": counts}
