"""visits: slot service methods."""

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

class VisitSlotMixin:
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
