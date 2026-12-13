"""visits: visit service methods."""

from __future__ import annotations
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session, joinedload
from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    commit,
    default_church_id,
    deny,
    ensure_father,
    ensure_visit_staff,
    is_assistant,
    is_unrestricted,
    my_father_assignment,
    scope_visit_assignments,
    scope_visit_persons,
)
from app.core.notifications.sender import deliver
from app.db.database import SessionLocal
from app.features.notification.models.notification_inbox import NotificationInbox
from app.features.notification.models.notification_log import NotificationLog
from app.features.notification.models.push_device import PushDevice
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.school_class.models.school_class import SchoolClass
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.visits.models import Visit, VisitReq, VisitTimeSheet
from app.features.visits.schemas import (
    VisitCreate,
    VisitRequestApprove,
    VisitRequestCreate,
    VisitRequestReject,
    VisitSlotCreate,
    VisitSlotUpdate,
    VisitUpdate,
)
from app.models.enums import VisitReqStatus

from ._shared import *  # noqa: F401,F403

class VisitMixin:
    def list_visits(
        self,
        person_id: int | None,
        father_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict]:
        self._validate_date_range(date_from, date_to)
        query = self._visit_query()
        staff_read = self._is_visit_staff()
        if not staff_read:
            if self.user.person_id is None:
                return []
            if person_id is not None and person_id != self.user.person_id:
                raise HTTPException(status_code=404, detail="سجلات الاعتراف غير موجودة.")
            person_id = self.user.person_id
        if person_id is not None:
            self._person(person_id)
            query = query.filter(Visit.person_id == person_id)
        if father_id is not None:
            self._father(father_id)
            query = query.filter(Visit.father_assignment_id == father_id)
        if date_from is not None:
            query = query.filter(Visit.visit_date >= date_from)
        if date_to is not None:
            query = query.filter(Visit.visit_date <= date_to)
        rows = query.order_by(Visit.visit_date.desc(), Visit.id.desc()).all()
        return [
            self._visit_out(row, include_note=self._may_view_note(row))
            for row in rows
        ]

    def create_visit(self, data: VisitCreate) -> dict:
        father = ensure_father(self.db, self.user)
        # شخص مش مسجل: بيتحفظ في persons وقت التسجيل، ولو الفصل متاح بيتعين
        # «ولد» فيه؛ ولو مش متاح التعيين بيتجاهل عادي.
        person = (
            self._person(data.person_id, invalid_status=422)
            if data.person_id is not None
            else self._create_person_for_booking(data.new_person)
        )
        if data.next_visit_date is not None and data.next_visit_date < data.visit_date:
            raise HTTPException(
                status_code=422,
                detail="ميعاد الاعتراف القادم لا يمكن أن يسبق تاريخ الاعتراف.",
            )
        if data.request_id is not None:
            request = (
                scope_visit_assignments(
                    self.db,
                    self.db.query(VisitRequest).join(
                        UserAssignment,
                        UserAssignment.id == VisitRequest.father_assignment_id,
                    ),
                    self.user,
                    church_id=father.church_id,
                )
                .filter(VisitRequest.id == data.request_id)
                .first()
            )
            if (
                request is None
                or request.father_assignment_id != father.id
                or request.person_id != person.id
                or request.status != VisitReqStatus.APPROVED
            ):
                raise HTTPException(
                    status_code=409,
                    detail="طلب الاعتراف يجب أن يكون مقبولًا ولنفس الشخص وأبونا.",
                )
            used_query = self.db.query(Visit.id).join(
                UserAssignment,
                UserAssignment.id == Visit.father_assignment_id,
            )
            if (
                scope_visit_assignments(
                    self.db, used_query, self.user, church_id=father.church_id
                )
                .filter(Visit.request_id == request.id)
                .first()
            ):
                raise HTTPException(
                    status_code=409, detail="تم تسجيل اعتراف لهذا الطلب من قبل."
                )
        visit = Visit(
            father_assignment_id=father.id,
            person_id=person.id,
            visit_date=data.visit_date,
            note=data.note,
            next_visit_date=data.next_visit_date,
            request_id=data.request_id,
        )
        self.db.add(visit)
        self._commit_visit_conflict("create visit record")
        self.db.refresh(visit)
        # «تاريخ الاعتراف الجاي» بيتحول لطلب حجز مقبول عند نفس أبونا،
        # ولو أبونا حدد وقت/مدة بيتسجلوا زي ما هو طلب.
        self._auto_request_next(
            father,
            person,
            data.next_visit_date,
            data.next_visit_time,
            data.next_visit_minutes,
        )
        visit = self._get_visit(visit.id)
        return self._visit_out(visit, include_note=True)

    def update_visit(self, visit_id: int, data: VisitUpdate) -> dict:
        visit = self._get_visit(visit_id)
        ensure_father(self.db, self.user, visit.father_assignment_id)
        visit_date = data.visit_date or visit.visit_date
        next_date = (
            data.next_visit_date
            if "next_visit_date" in data.model_fields_set
            else visit.next_visit_date
        )
        if next_date is not None and next_date < visit_date:
            raise HTTPException(
                status_code=422,
                detail="ميعاد الاعتراف القادم لا يمكن أن يسبق تاريخ الاعتراف.",
            )
        visit.visit_date = visit_date
        visit.next_visit_date = next_date
        if "note" in data.model_fields_set:
            visit.note = data.note
        self._commit_visit_conflict(f"update visit id={visit_id}")
        # تعديل التاريخ الجاي بيحجز الميعاد الجديد برضه (أو بيصحح وقته).
        if next_date is not None:
            father = self._father(visit.father_assignment_id)
            self._auto_request_next(
                father,
                visit.person,
                next_date,
                data.next_visit_time,
                data.next_visit_minutes,
            )
        return self._visit_out(self._get_visit(visit_id), include_note=True)

    #: طول الميعاد اللي بيتعمل أوتوماتيك من «تاريخ الاعتراف الجاي».
    AUTO_REQUEST_MINUTES = 20
    #: لو أبونا ملوش نافذة في اليوم ده، الميعاد المحاول يتقرح من هنا.
    AUTO_REQUEST_START = time(10, 0)
    #: آخر بداية ميعاد ممكنة في اليوم الافتراضي.
    AUTO_REQUEST_LAST = time(21, 0)

    def _auto_request_next(
        self,
        father: UserAssignment,
        person: Person,
        next_date: date | None,
        next_time: time | None = None,
        minutes: int | None = None,
    ) -> None:
        """يحوّل «تاريخ الاعتراف الجاي» لطلب حجز مقبول عند نفس أبونا.

        أبونا هو اللي مدخله، فالطلب بيتسجل مقبول على طول عشان السكرتارية تشوفه
        من غير موافقة تانية، وحتى لو اليوم مش ضمن نوافذ السكرتارية. المهم إن
        الميعاد يبقى فاضي: لو اليوم كله محجوز، مفيش طلب بيتعمل والميعاد بيتساب
        للاعتراف بس.
        """
        if next_date is None or next_date < datetime.now(CAIRO).date():
            return
        minutes = minutes or self.AUTO_REQUEST_MINUTES
        already = (
            self.db.query(VisitRequest.id)
            .filter(
                VisitRequest.person_id == person.id,
                VisitRequest.visit_date == next_date,
                VisitRequest.status.in_(ACTIVE_REQUEST_STATUSES),
            )
            .first()
        )
        if already is not None:
            # أبونا كتب وقت صريح: الطلب المقبول بيتظبط عليه (لو لسه ما اتسلّمش).
            if next_time is not None and already.status == VisitReqStatus.APPROVED:
                already.visit_time = next_time
                already.minutes = minutes
                self._commit_visit_conflict("auto visit request time from visit record")
            return
        # أبونا حدد الوقت بنفسه: بيتقبل زي ما هو من غير بحث عن ميعاد تاني.
        start = next_time or self._first_free_start(father, person, next_date, minutes)
        if start is None:
            return
        self.db.add(
            VisitRequest(
                father_assignment_id=father.id,
                person_id=person.id,
                requested_by=self.user_id,
                visit_date=next_date,
                visit_time=start,
                minutes=minutes,
                status=VisitReqStatus.APPROVED,
                responded_at=datetime.now(CAIRO),
                responded_by=self.user_id,
            )
        )
        self._commit_visit_conflict("auto visit request from next date")

    def _first_free_start(
        self,
        father: UserAssignment,
        person: Person,
        day: date,
        minutes: int | None = None,
    ) -> time | None:
        """أول ميعاد فاضي في يوم معيّن: داخل نوافذ أبونا لو موجودة، وإلا افتراضي."""
        starts: list[time] = []
        slots = (
            self.db.query(VisitTimeSheet)
            .filter(
                VisitTimeSheet.father_assignment_id == father.id,
                VisitTimeSheet.date == day,
            )
            .order_by(VisitTimeSheet.time_from)
            .all()
        )
        length = minutes or self.AUTO_REQUEST_MINUTES
        step = timedelta(minutes=length)
        for slot in slots:
            cursor = datetime.combine(day, slot.time_from)
            limit = datetime.combine(day, slot.time_to)
            while cursor + step <= limit:
                starts.append(cursor.time())
                cursor += step
        if not starts:
            cursor = datetime.combine(day, self.AUTO_REQUEST_START)
            limit = datetime.combine(day, self.AUTO_REQUEST_LAST)
            while cursor + step <= limit:
                starts.append(cursor.time())
                cursor += step
        busy = (
            self.db.query(VisitRequest)
            .filter(
                VisitRequest.visit_date == day,
                VisitRequest.status.in_(ACTIVE_REQUEST_STATUSES),
                or_(
                    VisitRequest.father_assignment_id == father.id,
                    VisitRequest.person_id == person.id,
                ),
            )
            .all()
        )
        for start in starts:
            end = self._time_end(start, length)
            if all(
                not self._overlaps(
                    start,
                    end,
                    row.visit_time,
                    self._time_end(row.visit_time, row.minutes),
                )
                for row in busy
            ):
                return start
        return None

    def delete_visit(self, visit_id: int) -> None:
        visit = self._get_visit(visit_id)
        ensure_father(self.db, self.user, visit.father_assignment_id)
        self.db.delete(visit)
        commit(self.db, f"delete visit id={visit_id}")

    def overview(
        self,
        status_filter: str | None,
        class_id: int | None,
        days: int,
    ) -> list[dict]:
        ensure_visit_staff(self.db, self.user, self.church_id())
        if days < 1:
            raise HTTPException(status_code=422, detail="days يجب أن يكون يومًا واحدًا على الأقل.")
        church_id = self.church_id()
        assignment_rows = (
            scope_visit_assignments(
                self.db,
                self.db.query(UserAssignment, Person, Role.name),
                self.user,
                church_id=church_id,
            )
            .join(Person, Person.id == UserAssignment.person_id)
            .join(Role, Role.id == UserAssignment.role_id)
            .filter(
                UserAssignment.is_active.is_(True),
                Role.name.in_(("BOY", "TEACHER")),
            )
            .order_by(UserAssignment.person_id, UserAssignment.id)
            .all()
        )
        people: dict[int, tuple[Person, int | None, int]] = {}
        for assignment, person, role_name in assignment_rows:
            if class_id is not None and assignment.class_id != class_id:
                continue
            priority = 0 if role_name == "BOY" else 1
            existing = people.get(person.id)
            if existing is None or priority < existing[2]:
                people[person.id] = (person, assignment.class_id, priority)
        if class_id is not None:
            klass = (
                scope_church(
                    self.db.query(SchoolClass), SchoolClass, self.user
                )
                .filter(
                    SchoolClass.id == class_id,
                    SchoolClass.church_id == church_id,
                )
                .first()
            )
            if klass is None:
                raise HTTPException(status_code=404, detail="الفصل غير موجود في الكنيسة.")
        now = datetime.now(CAIRO)
        today = now.date()
        threshold = today - timedelta(days=days)
        person_ids = list(people)
        latest_by_person: dict[int, Visit] = {}
        upcoming_person_ids: set[int] = set()
        if person_ids:
            visits_query = self.db.query(Visit).join(
                UserAssignment,
                UserAssignment.id == Visit.father_assignment_id,
            ).options(
                joinedload(Visit.father).joinedload(UserAssignment.person)
            )
            visits = (
                scope_visit_assignments(
                    self.db, visits_query, self.user, church_id=church_id
                )
                .filter(Visit.person_id.in_(person_ids))
                .order_by(Visit.visit_date.desc(), Visit.id.desc())
                .all()
            )
            for visit in visits:
                latest_by_person.setdefault(visit.person_id, visit)
            upcoming_query = self.db.query(VisitRequest.person_id).join(
                UserAssignment,
                UserAssignment.id == VisitRequest.father_assignment_id,
            )
            upcoming_person_ids = {
                person_id
                for (person_id,) in scope_visit_assignments(
                    self.db, upcoming_query, self.user, church_id=church_id
                )
                .filter(
                    VisitRequest.person_id.in_(person_ids),
                    VisitRequest.status == VisitReqStatus.APPROVED,
                    (
                        (VisitRequest.visit_date > today)
                        | (
                            (VisitRequest.visit_date == today)
                            & (
                                VisitRequest.visit_time
                                >= now.time().replace(tzinfo=None)
                            )
                        )
                    ),
                )
                .distinct()
                .all()
            }
        result = []
        for person, person_class_id, _ in people.values():
            latest = latest_by_person.get(person.id)
            last_date = latest.visit_date if latest else None
            next_date = latest.next_visit_date if latest else None
            days_since = (today - last_date).days if last_date else None
            if latest is None:
                visit_status = "never"
            elif (next_date is not None and next_date < today) or (
                next_date is None and last_date < threshold
            ):
                visit_status = "overdue"
            else:
                visit_status = "regular"
            upcoming = person.id in upcoming_person_ids
            if status_filter is not None and status_filter != visit_status:
                continue
            result.append(
                {
                    "person_id": person.id,
                    "name": person.full_name,
                    "class_id": person_class_id,
                    "last_visit_date": last_date,
                    "last_father_name": (
                        latest.father.person.full_name if latest else None
                    ),
                    "next_visit_date": next_date,
                    "days_since_last": days_since,
                    "status": visit_status,
                    "has_upcoming_request": upcoming,
                }
            )
        order = {"overdue": 0, "never": 1, "regular": 2}

        def sort_date(row: dict) -> date:
            next_date = row["next_visit_date"]
            if (
                row["status"] == "overdue"
                and next_date is not None
                and next_date < today
            ):
                return next_date
            return row["last_visit_date"] or date.min

        result.sort(
            key=lambda row: (
                order[row["status"]],
                sort_date(row),
                row["name"].casefold(),
            )
        )
        return result
