"""visits: base service methods."""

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

class VisitBaseMixin:
    def church_id(self) -> int:
        if is_unrestricted(self.user):
            selected = getattr(self.user, "selected_church_id", None)
            if selected is None:
                return int(default_church_id(self.db))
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

    def _request_query(self) -> Query:
        query = (
            self.db.query(VisitRequest)
            .join(UserAssignment, UserAssignment.id == VisitRequest.father_assignment_id)
            .options(
                joinedload(VisitRequest.father).joinedload(UserAssignment.person),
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
            "father_name": request.father.person.full_name,
            "person_id": request.person_id,
            "person_name": request.person.full_name,
            "person_phone": request.person.phone,
            "person_phone_2": request.person.phone_2,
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

    def _visit_query(self) -> Query:
        query = (
            self.db.query(Visit)
            .join(UserAssignment, UserAssignment.id == Visit.father_assignment_id)
            .options(
                joinedload(Visit.father).joinedload(UserAssignment.person),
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
            "father_name": visit.father.person.full_name,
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

    def _get_visit(self, visit_id: int) -> Visit:
        visit = self._visit_query().filter(Visit.id == visit_id).first()
        if visit is None:
            raise HTTPException(status_code=404, detail="سجل الاعتراف غير موجود.")
        return visit
