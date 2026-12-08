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
from app.features.visits.models.visit import Visit, VisitRequest, VisitTimeSheet
from app.features.visits.schemas.visit import (
    VisitCreate,
    VisitRequestApprove,
    VisitRequestCreate,
    VisitRequestReject,
    VisitSlotCreate,
    VisitSlotUpdate,
    VisitUpdate,
)
from app.models.enums import VisitReqStatus

logger = get_logger(__name__)
CAIRO = ZoneInfo("Africa/Cairo")
ACTIVE_REQUEST_STATUSES = (VisitReqStatus.PENDING, VisitReqStatus.APPROVED)


def send_visit_notification(
    church_id: int,
    user_ids: list[int],
    title: str,
    body: str,
    tag: str,
) -> None:
    """Persist inbox copies and deliver push without affecting the API write."""
    db = SessionLocal()
    try:
        recipients = sorted(set(user_ids))
        existing = {
            user_id
            for (user_id,) in db.query(User.id)
            .filter(User.id.in_(recipients or [-1]), User.church_id == church_id)
            .all()
        }
        if not existing:
            return
        log = NotificationLog(
            church_id=church_id,
            kind="visit",
            title=title,
            body=body,
            link="#/visits",
            audience="all",
            sender_id=None,
        )
        db.add(log)
        db.flush()
        db.add_all(
            [
                NotificationInbox(
                    church_id=church_id,
                    user_id=user_id,
                    log_id=log.id,
                    kind="visit",
                    title=title,
                    body=body,
                    link="#/visits",
                )
                for user_id in existing
            ]
        )
        db.commit()
        devices = (
            db.query(PushDevice)
            .filter(
                PushDevice.church_id == church_id,
                PushDevice.user_id.in_(existing),
            )
            .all()
        )
        sent, failed = deliver(
            db, devices, title, body, link="#/visits", tag=tag
        )
        log.sent, log.failed = sent, failed
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not send visit notification")
    finally:
        db.close()


class VisitService(BaseService):
    def church_id(self) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if selected is None:
                deny("اختار الكنيسة أولًا.", status.HTTP_403_FORBIDDEN)
            return int(selected)
        if self.user.church_id is None:
            deny("الحساب غير مرتبط بكنيسة.")
        return int(self.user.church_id)

    def _father_query(self) -> Query:
        return (
            scope_visit_assignments(
                self.db, self.db.query(UserAssignment), self.user, church_id=self.church_id()
            )
            .join(Role, Role.id == UserAssignment.role_id)
            .options(joinedload(UserAssignment.person), joinedload(UserAssignment.role))
            .filter(
                UserAssignment.is_active.is_(True),
                Role.name == "ABONA",
            )
        )

    def _father(self, assignment_id: int, *, invalid_status: int = 404) -> UserAssignment:
        assignment = self._father_query().filter(
            UserAssignment.id == assignment_id
        ).first()
        if assignment is None:
            raise HTTPException(
                status_code=invalid_status,
                detail="أبونا غير موجود في الكنيسة المختارة أو غير نشط.",
            )
        return assignment

    def _person(self, person_id: int, *, invalid_status: int = 404) -> Person:
        person = (
            scope_visit_persons(
                self.db, self.db.query(Person), self.user, church_id=self.church_id()
            )
            .filter(Person.id == person_id)
            .first()
        )
        if person is None:
            raise HTTPException(
                status_code=invalid_status,
                detail="الشخص غير موجود في الكنيسة المختارة.",
            )
        return person

    def _can_manage_father(self, assignment: UserAssignment) -> None:
        own = my_father_assignment(self.db, self.user)
        if own is not None and own.id == assignment.id:
            return
        if is_assistant(self.db, self.user, assignment.church_id) or is_unrestricted(
            self.user
        ):
            ensure_visit_staff(self.db, self.user, assignment.church_id)
            return
        deny("أبونا يعدل مواعيده هو فقط، والسكرتارية تدير مواعيد الكنيسة.")

    def _notify(
        self,
        background: BackgroundTasks | None,
        user_ids: list[int],
        title: str,
        body: str,
        tag: str,
    ) -> None:
        if background is not None and user_ids:
            background.add_task(
                send_visit_notification,
                self.church_id(),
                sorted(set(user_ids)),
                title,
                body,
                tag,
            )

    def _father_user_ids(self, assignment_id: int) -> list[int]:
        assignment = self._father(assignment_id)
        ids = [
            user_id
            for (user_id,) in self.db.query(User.id)
            .filter(
                User.person_id == assignment.person_id,
                User.church_id == assignment.church_id,
            )
            .all()
        ]
        assistant_ids = (
            self.db.query(User.id)
            .join(UserAssignment, UserAssignment.person_id == User.person_id)
            .join(Role, Role.id == UserAssignment.role_id)
            .filter(
                User.church_id == assignment.church_id,
                UserAssignment.church_id == assignment.church_id,
                UserAssignment.is_active.is_(True),
                Role.name == "ASSEST",
            )
            .distinct()
            .all()
        )
        return ids + [user_id for (user_id,) in assistant_ids]

    def _request_user_ids(self, request: VisitRequest) -> list[int]:
        ids = [request.requested_by]
        ids.extend(
            user_id
            for (user_id,) in self.db.query(User.id)
            .filter(
                User.person_id == request.person_id,
                User.church_id == self.church_id(),
            )
            .all()
        )
        return ids

    @staticmethod
    def _time_end(start: time, minutes: int) -> time:
        result = datetime.combine(date.min, start) + timedelta(minutes=minutes)
        if result.date() != date.min:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="مدة الموعد تتجاوز نهاية اليوم.",
            )
        return result.time()

    @staticmethod
    def _overlaps(start: time, end: time, other_start: time, other_end: time) -> bool:
        return start < other_end and other_start < end

    @staticmethod
    def _ensure_future(visit_date: date, visit_time: time) -> None:
        now = datetime.now(CAIRO)
        local_time = now.time().replace(tzinfo=None)
        if visit_date < now.date() or (
            visit_date == now.date() and visit_time <= local_time
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="لا يمكن حجز ميعاد مضى.",
            )

    def _ensure_window(
        self,
        father_id: int,
        visit_date: date,
        visit_time: time,
        minutes: int,
    ) -> None:
        end = self._time_end(visit_time, minutes)
        query = self.db.query(VisitTimeSheet).join(
            UserAssignment,
            UserAssignment.id == VisitTimeSheet.father_assignment_id,
        )
        slots = (
            scope_visit_assignments(
                self.db,
                query,
                self.user,
                church_id=self._father(father_id).church_id,
            )
            .filter(
                VisitTimeSheet.father_assignment_id == father_id,
                VisitTimeSheet.date == visit_date,
            )
            .order_by(VisitTimeSheet.time_from)
            .all()
        )
        if not any(slot.time_from <= visit_time and end <= slot.time_to for slot in slots):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="الميعاد لا يقع بالكامل داخل نافذة متاحة لأبونا.",
            )

    def _ensure_no_overlap(
        self,
        father_id: int,
        person_id: int,
        visit_date: date,
        visit_time: time,
        minutes: int,
        *,
        exclude_request_id: int | None = None,
    ) -> None:
        end = self._time_end(visit_time, minutes)
        father = self._father(father_id)
        query = self.db.query(VisitRequest).join(
            UserAssignment,
            UserAssignment.id == VisitRequest.father_assignment_id,
        )
        query = scope_visit_assignments(
            self.db, query, self.user, church_id=father.church_id
        ).filter(
            VisitRequest.visit_date == visit_date,
            VisitRequest.status.in_(ACTIVE_REQUEST_STATUSES),
            or_(
                VisitRequest.father_assignment_id == father_id,
                VisitRequest.person_id == person_id,
            ),
        )
        if exclude_request_id is not None:
            query = query.filter(VisitRequest.id != exclude_request_id)
        for existing in query.all():
            existing_end = self._time_end(existing.visit_time, existing.minutes)
            if existing.father_assignment_id == father_id and self._overlaps(
                visit_time, end, existing.visit_time, existing_end
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="الميعاد اتحجز بالفعل.",
                )
            if existing.person_id == person_id and self._overlaps(
                visit_time, end, existing.visit_time, existing_end
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="الشخص لديه حجز آخر متداخل في نفس الوقت.",
                )

    def _commit_visit_conflict(self, context: str) -> None:
        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            logger.info("Visit constraint conflict while %s: %s", context, exc.orig)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="الميعاد اتحجز بالفعل أو يوجد تعارض في بيانات الاعتراف.",
            ) from exc
        except Exception:
            self.db.rollback()
            logger.exception("Database error while %s", context)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="حدث خطأ أثناء حفظ بيانات الاعتراف.",
            ) from None

    @staticmethod
    def _validate_date_range(
        date_from: date | None, date_to: date | None
    ) -> None:
        if date_from is not None and date_to is not None and date_from > date_to:
            raise HTTPException(
                status_code=422,
                detail="تاريخ البداية لا يمكن أن يكون بعد تاريخ النهاية.",
            )

    # ---------------------------------------------------------- fathers/slots
    def list_fathers(self) -> list[dict[str, Any]]:
        return [
            {"father_id": row.id, "father_name": row.person.full_name}
            for row in self._father_query().order_by(UserAssignment.id).all()
        ]

    def list_slots(
        self,
        father_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[VisitTimeSheet]:
        self.church_id()
        self._validate_date_range(date_from, date_to)
        query = self.db.query(VisitTimeSheet).join(
            UserAssignment,
            UserAssignment.id == VisitTimeSheet.father_assignment_id,
        ).join(Role, Role.id == UserAssignment.role_id)
        query = scope_visit_assignments(
            self.db, query, self.user, church_id=self.church_id()
        ).filter(
            UserAssignment.is_active.is_(True),
            Role.name == "ABONA",
        )
        if father_id is not None:
            self._father(father_id)
            query = query.filter(VisitTimeSheet.father_assignment_id == father_id)
        if date_from is not None:
            query = query.filter(VisitTimeSheet.date >= date_from)
        if date_to is not None:
            query = query.filter(VisitTimeSheet.date <= date_to)
        return query.order_by(
            VisitTimeSheet.date, VisitTimeSheet.time_from, VisitTimeSheet.id
        ).all()

    def available_slots(self, father_id: int, slot_date: date) -> list[dict]:
        self._father(father_id)
        now = datetime.now(CAIRO)
        if slot_date < now.date():
            return []
        request_query = self.db.query(VisitRequest).join(
            UserAssignment,
            UserAssignment.id == VisitRequest.father_assignment_id,
        )
        requests = (
            scope_visit_assignments(
                self.db,
                request_query,
                self.user,
                church_id=self._father(father_id).church_id,
            )
            .filter(
                VisitRequest.father_assignment_id == father_id,
                VisitRequest.visit_date == slot_date,
                VisitRequest.status.in_(ACTIVE_REQUEST_STATUSES),
            )
            .all()
        )
        busy = sorted(
            (
                request.visit_time,
                self._time_end(request.visit_time, request.minutes),
            )
            for request in requests
        )
        available: list[dict] = []
        slot_query = self.db.query(VisitTimeSheet).join(
            UserAssignment,
            UserAssignment.id == VisitTimeSheet.father_assignment_id,
        )
        for slot in (
            scope_visit_assignments(
                self.db,
                slot_query,
                self.user,
                church_id=self._father(father_id).church_id,
            )
            .filter(
                VisitTimeSheet.father_assignment_id == father_id,
                VisitTimeSheet.date == slot_date,
            )
            .order_by(VisitTimeSheet.time_from)
            .all()
        ):
            start = slot.time_from
            if slot_date == now.date():
                start = max(start, now.time().replace(tzinfo=None))
            cursor = start
            for busy_start, busy_end in busy:
                if busy_end <= cursor or busy_start >= slot.time_to:
                    continue
                if busy_start > cursor:
                    available.append({"time_from": cursor, "time_to": busy_start})
                cursor = max(cursor, busy_end)
                if cursor >= slot.time_to:
                    break
            if cursor < slot.time_to:
                available.append({"time_from": cursor, "time_to": slot.time_to})
        return [item for item in available if item["time_from"] < item["time_to"]]

    def create_slot(self, data: VisitSlotCreate) -> VisitTimeSheet:
        father = self._father(data.father_id)
        self._can_manage_father(father)
        slot = VisitTimeSheet(
            father_assignment_id=father.id,
            date=data.date,
            time_from=data.time_from,
            time_to=data.time_to,
            created_by=self.user_id,
        )
        self.db.add(slot)
        self._commit_visit_conflict("create visit slot")
        self.db.refresh(slot)
        return slot

    def _get_slot(self, slot_id: int) -> VisitTimeSheet:
        query = (
            self.db.query(VisitTimeSheet)
            .join(UserAssignment, UserAssignment.id == VisitTimeSheet.father_assignment_id)
        )
        query = scope_visit_assignments(
            self.db, query, self.user, church_id=self.church_id()
        )
        slot = query.filter(VisitTimeSheet.id == slot_id).first()
        if slot is None:
            raise HTTPException(status_code=404, detail="نافذة المواعيد غير موجودة.")
        return slot

    def update_slot(
        self, slot_id: int, data: VisitSlotUpdate
    ) -> VisitTimeSheet:
        slot = self._get_slot(slot_id)
        father = self._father(slot.father_assignment_id)
        self._can_manage_father(father)
        slot_date = data.date if data.date is not None else slot.date
        start = data.time_from if data.time_from is not None else slot.time_from
        end = data.time_to if data.time_to is not None else slot.time_to
        if end <= start:
            raise HTTPException(
                status_code=422, detail="وقت نهاية النافذة يجب أن يكون بعد بدايتها."
            )
        affected = []
        request_query = self.db.query(VisitRequest).join(
            UserAssignment,
            UserAssignment.id == VisitRequest.father_assignment_id,
        )
        for request in (
            scope_visit_assignments(
                self.db,
                request_query,
                self.user,
                church_id=father.church_id,
            )
            .filter(
                VisitRequest.father_assignment_id == father.id,
                VisitRequest.visit_date == slot.date,
                VisitRequest.status.in_(ACTIVE_REQUEST_STATUSES),
            )
            .order_by(VisitRequest.id)
            .all()
        ):
            request_end = self._time_end(request.visit_time, request.minutes)
            if slot_date != slot.date or not (
                start <= request.visit_time and request_end <= end
            ):
                affected.append(request.id)
        if affected:
            raise HTTPException(
                status_code=409,
                detail=f"تعديل النافذة سيخرج الطلبات النشطة التالية منها: {affected}.",
            )
        slot.date, slot.time_from, slot.time_to = slot_date, start, end
        self._commit_visit_conflict("update visit slot")
        self.db.refresh(slot)
        return slot

    def delete_slot(self, slot_id: int) -> None:
        slot = self._get_slot(slot_id)
        father = self._father(slot.father_assignment_id)
        self._can_manage_father(father)
        affected = [
            row.id
            for row in scope_visit_assignments(
                self.db,
                self.db.query(VisitRequest.id).join(
                    UserAssignment,
                    UserAssignment.id == VisitRequest.father_assignment_id,
                ),
                self.user,
                church_id=father.church_id,
            )
            .filter(
                VisitRequest.father_assignment_id == father.id,
                VisitRequest.visit_date == slot.date,
                VisitRequest.status.in_(ACTIVE_REQUEST_STATUSES),
                VisitRequest.visit_time >= slot.time_from,
                VisitRequest.visit_time < slot.time_to,
            )
            .all()
        ]
        if affected:
            raise HTTPException(
                status_code=409,
                detail=f"لا يمكن حذف النافذة؛ الطلبات النشطة المتأثرة: {affected}.",
            )
        self.db.delete(slot)
        commit(self.db, f"delete visit slot id={slot_id}")

    # --------------------------------------------------------------- requests
    def _request_query(self) -> Query:
        query = (
            self.db.query(VisitRequest)
            .join(UserAssignment, UserAssignment.id == VisitRequest.father_assignment_id)
            .options(
                joinedload(VisitRequest.father_assignment).joinedload(
                    UserAssignment.person
                ),
                joinedload(VisitRequest.person),
                joinedload(VisitRequest.requester).joinedload(User.person),
                joinedload(VisitRequest.responder).joinedload(User.person),
            )
        )
        return scope_visit_assignments(
            self.db, query, self.user, church_id=self.church_id()
        )

    def _is_visit_staff(self) -> bool:
        if is_unrestricted(self.user) or is_assistant(
            self.db, self.user, self.church_id()
        ):
            return True
        return my_father_assignment(self.db, self.user) is not None

    def _can_manage_request(self, request: VisitRequest) -> None:
        father = self._father(request.father_assignment_id)
        if is_unrestricted(self.user) or is_assistant(
            self.db, self.user, father.church_id
        ):
            ensure_visit_staff(self.db, self.user, father.church_id)
            return
        ensure_father(self.db, self.user, father.id)

    def _visible_request(self, request_id: int) -> VisitRequest:
        request = self._request_query().filter(VisitRequest.id == request_id).first()
        if request is None:
            raise HTTPException(status_code=404, detail="طلب الاعتراف غير موجود.")
        if (
            request.requested_by == self.user_id
            or request.person_id == self.user.person_id
            or self._is_visit_staff()
        ):
            return request
        raise HTTPException(status_code=404, detail="طلب الاعتراف غير موجود.")

    @staticmethod
    def _request_out(request: VisitRequest) -> dict:
        return {
            "id": request.id,
            "father_id": request.father_assignment_id,
            "father_name": request.father_assignment.person.full_name,
            "person_id": request.person_id,
            "person_name": request.person.full_name,
            "requested_by": request.requested_by,
            "requested_by_name": (
                request.requester.display_name if request.requester else None
            ),
            "visit_date": request.visit_date,
            "visit_time": request.visit_time,
            "minutes": request.minutes,
            "status": request.status,
            "orig_visit_date": request.orig_visit_date,
            "orig_visit_time": request.orig_visit_time,
            "reject_reason": request.reject_reason,
            "requested_at": request.requested_at,
            "responded_at": request.responded_at,
            "responded_by_name": (
                request.responder.display_name if request.responder else None
            ),
        }

    def list_requests(
        self,
        status_filter: VisitReqStatus | None,
        father_id: int | None,
        person_id: int | None,
        date_from: date | None,
        date_to: date | None,
        mine: bool | None,
    ) -> list[dict]:
        self._validate_date_range(date_from, date_to)
        query = self._request_query()
        if not self._is_visit_staff():
            query = query.filter(
                (VisitRequest.requested_by == self.user_id)
                | (VisitRequest.person_id == (self.user.person_id or -1))
            )
        elif my_father_assignment(self.db, self.user) is not None and not (
            is_assistant(self.db, self.user, self.church_id()) or is_unrestricted(self.user)
        ):
            query = query.filter(
                VisitRequest.father_assignment_id
                == my_father_assignment(self.db, self.user).id
            )
        if mine is True:
            query = query.filter(
                (VisitRequest.requested_by == self.user_id)
                | (VisitRequest.person_id == (self.user.person_id or -1))
            )
        elif mine is False:
            query = query.filter(
                VisitRequest.requested_by != self.user_id,
                VisitRequest.person_id != (self.user.person_id or -1),
            )
        if status_filter is not None:
            query = query.filter(VisitRequest.status == status_filter)
        if father_id is not None:
            self._father(father_id)
            query = query.filter(VisitRequest.father_assignment_id == father_id)
        if person_id is not None:
            self._person(person_id)
            query = query.filter(VisitRequest.person_id == person_id)
        if date_from is not None:
            query = query.filter(VisitRequest.visit_date >= date_from)
        if date_to is not None:
            query = query.filter(VisitRequest.visit_date <= date_to)
        return [
            self._request_out(row)
            for row in query.order_by(
                VisitRequest.visit_date, VisitRequest.visit_time, VisitRequest.id
            ).all()
        ]

    def get_request(self, request_id: int) -> dict:
        return self._request_out(self._visible_request(request_id))

    def create_request(
        self,
        data: VisitRequestCreate,
        background: BackgroundTasks | None = None,
    ) -> dict:
        father = self._father(data.father_id, invalid_status=422)
        person = self._person(data.person_id, invalid_status=422)
        self._ensure_future(data.visit_date, data.visit_time)
        self._ensure_window(
            father.id, data.visit_date, data.visit_time, data.minutes
        )
        self._ensure_no_overlap(
            father.id,
            person.id,
            data.visit_date,
            data.visit_time,
            data.minutes,
        )
        request = VisitRequest(
            father_assignment_id=father.id,
            person_id=person.id,
            requested_by=self.user_id,
            visit_date=data.visit_date,
            visit_time=data.visit_time,
            minutes=data.minutes,
            status=VisitReqStatus.PENDING,
        )
        self.db.add(request)
        self._commit_visit_conflict("create visit request")
        self.db.refresh(request)
        request = self._visible_request(request.id)
        self._notify(
            background,
            self._father_user_ids(father.id),
            "طلب اعتراف جديد",
            f"طلب {person.full_name} ميعاد اعتراف يوم {data.visit_date}.",
            f"visit-request-{request.id}",
        )
        return self._request_out(request)

    def approve_request(
        self,
        request_id: int,
        data: VisitRequestApprove,
        background: BackgroundTasks | None = None,
    ) -> dict:
        request = self._visible_request(request_id)
        self._can_manage_request(request)
        if request.status != VisitReqStatus.PENDING:
            raise HTTPException(status_code=409, detail="لا يمكن قبول طلب بهذه الحالة.")
        new_date = data.visit_date or request.visit_date
        new_time = data.visit_time or request.visit_time
        new_minutes = data.minutes or request.minutes
        changed = (new_date, new_time, new_minutes) != (
            request.visit_date,
            request.visit_time,
            request.minutes,
        )
        if changed:
            self._ensure_future(new_date, new_time)
            self._ensure_window(
                request.father_assignment_id, new_date, new_time, new_minutes
            )
            self._ensure_no_overlap(
                request.father_assignment_id,
                request.person_id,
                new_date,
                new_time,
                new_minutes,
                exclude_request_id=request.id,
            )
            request.orig_visit_date = request.visit_date
            request.orig_visit_time = request.visit_time
            request.visit_date, request.visit_time, request.minutes = (
                new_date,
                new_time,
                new_minutes,
            )
        request.status = VisitReqStatus.APPROVED
        request.responded_at = datetime.now(CAIRO)
        request.responded_by = self.user_id
        self._commit_visit_conflict("approve visit request")
        request = self._visible_request(request_id)
        body = (
            f"تم قبول طلب الاعتراف بعد تعديل الميعاد إلى {new_date} الساعة {new_time}."
            if changed
            else f"تم قبول طلب الاعتراف يوم {request.visit_date} الساعة {request.visit_time}."
        )
        self._notify(
            background,
            self._request_user_ids(request),
            "تم قبول طلب الاعتراف",
            body,
            f"visit-request-{request.id}",
        )
        return self._request_out(request)

    def reject_request(
        self,
        request_id: int,
        data: VisitRequestReject,
        background: BackgroundTasks | None = None,
    ) -> dict:
        request = self._visible_request(request_id)
        self._can_manage_request(request)
        if request.status != VisitReqStatus.PENDING:
            raise HTTPException(status_code=409, detail="لا يمكن رفض طلب بهذه الحالة.")
        request.status = VisitReqStatus.REJECTED
        request.reject_reason = data.reason.strip() if data.reason else None
        request.responded_at = datetime.now(CAIRO)
        request.responded_by = self.user_id
        self._commit_visit_conflict("reject visit request")
        request = self._visible_request(request_id)
        self._notify(
            background,
            self._request_user_ids(request),
            "تم رفض طلب الاعتراف",
            data.reason or "تم رفض طلب الاعتراف.",
            f"visit-request-{request.id}",
        )
        return self._request_out(request)

    def cancel_request(
        self, request_id: int, background: BackgroundTasks | None = None
    ) -> dict:
        request = self._visible_request(request_id)
        if request.status not in ACTIVE_REQUEST_STATUSES:
            raise HTTPException(status_code=409, detail="لا يمكن إلغاء طلب بهذه الحالة.")
        if request.requested_by != self.user_id:
            self._can_manage_request(request)
        request.status = VisitReqStatus.CANCELLED
        request.responded_at = datetime.now(CAIRO)
        request.responded_by = self.user_id
        self._commit_visit_conflict("cancel visit request")
        request = self._visible_request(request_id)
        self._notify(
            background,
            self._request_user_ids(request),
            "تم إلغاء طلب الاعتراف",
            f"تم إلغاء طلب الاعتراف يوم {request.visit_date}.",
            f"visit-request-{request.id}",
        )
        return self._request_out(request)

    # ---------------------------------------------------------------- visits
    def _visit_query(self) -> Query:
        query = (
            self.db.query(Visit)
            .join(UserAssignment, UserAssignment.id == Visit.father_assignment_id)
            .options(
                joinedload(Visit.father_assignment).joinedload(UserAssignment.person),
                joinedload(Visit.person),
            )
        )
        return scope_visit_assignments(
            self.db, query, self.user, church_id=self.church_id()
        )

    def _visit_out(self, visit: Visit, include_note: bool) -> dict:
        result = {
            "id": visit.id,
            "father_id": visit.father_assignment_id,
            "father_name": visit.father_assignment.person.full_name,
            "person_id": visit.person_id,
            "person_name": visit.person.full_name,
            "visit_date": visit.visit_date,
            "next_visit_date": visit.next_visit_date,
            "request_id": visit.request_id,
        }
        if include_note:
            result["note"] = visit.note
        return result

    def _may_view_note(self, visit: Visit) -> bool:
        if is_unrestricted(self.user):
            return False
        own_father = my_father_assignment(self.db, self.user)
        return (
            own_father is not None
            and visit.father_assignment_id == own_father.id
        )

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

    def _get_visit(self, visit_id: int) -> Visit:
        visit = self._visit_query().filter(Visit.id == visit_id).first()
        if visit is None:
            raise HTTPException(status_code=404, detail="سجل الاعتراف غير موجود.")
        return visit

    def create_visit(self, data: VisitCreate) -> dict:
        father = ensure_father(self.db, self.user)
        person = self._person(data.person_id, invalid_status=422)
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
        return self._visit_out(self._get_visit(visit_id), include_note=True)

    def delete_visit(self, visit_id: int) -> None:
        visit = self._get_visit(visit_id)
        ensure_father(self.db, self.user, visit.father_assignment_id)
        self.db.delete(visit)
        commit(self.db, f"delete visit id={visit_id}")

    # --------------------------------------------------------------- overview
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
                joinedload(Visit.father_assignment).joinedload(
                    UserAssignment.person
                )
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
                        latest.father_assignment.person.full_name if latest else None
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
