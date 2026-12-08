"""visits: request service methods."""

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

class VisitRequestMixin:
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
