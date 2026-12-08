"""inventory: request service methods."""

from __future__ import annotations
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, joinedload
from app.config.logger import get_logger
from app.core.data.base import BaseService
from app.core.data.common import (
    commit,
    default_church_id,
    deny,
    ensure_inventory_reader,
    ensure_inventory_staff,
    is_inventory_staff,
    is_unrestricted,
    scope_church,
)
from app.core.notifications.sender import deliver
from app.db.database import SessionLocal
from app.features.school_class.models.school_class import SchoolClass
from app.features.notification.models.notification_inbox import NotificationInbox
from app.features.notification.models.notification_log import NotificationLog
from app.features.notification.models.push_device import PushDevice
from app.features.person.models.person import Person
from app.features.role.models.role import Role
from app.features.user.models.user import User
from app.features.user_assignment.models.user_assignment import UserAssignment
from app.features.inventory.models import (
    InventoryCategory,
    InventoryIssue,
    InventoryIssueLine,
    InventoryItem,
    InventoryMovement,
    InventoryRequest,
    InventoryRequestLine,
)
from app.features.inventory.schemas import (
    InventoryAdjust,
    InventoryCategoryCreate,
    InventoryCategoryUpdate,
    InventoryIssueCreate,
    InventoryIssueReturn,
    InventoryIssueVoid,
    InventoryItemCreate,
    InventoryItemUpdate,
    InventoryRequestApprove,
    InventoryRequestCreate,
    InventoryRequestReject,
    InventoryStockIn,
    InventoryWriteOff,
)
from app.models.enums import InvMovementType, InvRequestStatus

from ._shared import *  # noqa: F401,F403

class InventoryRequestMixin:
    def list_requests(
        self,
        *,
        request_status: InvRequestStatus | None,
        mine: bool | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict]:
        self._ensure_reader()
        self._validate_date_range(date_from, date_to)
        staff = is_inventory_staff(self.db, self.user, self.church_id())
        query = self._request_query()
        if request_status is not None:
            query = query.filter(InventoryRequest.status == request_status)
        if not staff or mine is True:
            query = query.filter(InventoryRequest.requested_by == self.user_id)
        if date_from is not None:
            query = query.filter(
                InventoryRequest.requested_at >= self._day_start(date_from)
            )
        if date_to is not None:
            query = query.filter(
                InventoryRequest.requested_at
                < self._day_start(date_to + timedelta(days=1))
            )
        rows = query.order_by(
            InventoryRequest.requested_at.desc(), InventoryRequest.id.desc()
        ).all()
        return [self._request_out(row) for row in rows]

    def get_request(self, request_id: int) -> dict:
        self._ensure_reader()
        request = self._request(request_id)
        if (
            not is_inventory_staff(self.db, self.user, request.church_id)
            and request.requested_by != self.user_id
        ):
            raise HTTPException(status_code=404, detail="الطلب غير موجود.")
        return self._request_out(request)

    def create_request(
        self,
        data: InventoryRequestCreate,
        background: BackgroundTasks | None = None,
    ) -> dict:
        self._ensure_reader()
        if data.class_id is not None:
            school_class = (
                scope_church(self.db.query(SchoolClass), SchoolClass, self.user)
                .filter(
                    SchoolClass.id == data.class_id,
                    SchoolClass.church_id == self.church_id(),
                )
                .first()
            )
            if school_class is None:
                raise HTTPException(status_code=404, detail="الفصل غير موجود.")
        items = self._lock_items([line.item_id for line in data.lines])
        reserved = self._reserved_by_items(list(items))
        for line in data.lines:
            item = items[line.item_id]
            available = item.qty_on_hand - reserved.get(item.id, 0)
            if line.qty > available:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"الكمية المطلوبة من «{item.name}» أكبر من المتاح "
                        f"({available} {item.unit})."
                    ),
                )
        # سطور «صنف مش موجود»: بنتأكد بس إن التصنيف (لو اتحدد) للكنيسة دي.
        for line in data.custom_lines:
            if line.category_id is not None:
                self._category(line.category_id)
        request = InventoryRequest(
            church_id=self.church_id(),
            requested_by=self.user_id,
            class_id=data.class_id,
            needed_date=data.needed_date,
            purpose=data.purpose,
            status=InvRequestStatus.PENDING,
        )
        self.db.add(request)
        self.db.flush()
        for line in data.lines:
            self.db.add(
                InventoryRequestLine(
                    request_id=request.id,
                    item_id=line.item_id,
                    qty_requested=line.qty,
                    note=line.note,
                )
            )
        for line in data.custom_lines:
            self.db.add(
                InventoryRequestLine(
                    request_id=request.id,
                    item_id=None,
                    requested_name=line.name,
                    requested_unit=line.unit,
                    requested_category_id=line.category_id,
                    qty_requested=line.qty,
                    note=line.note,
                )
            )
        self._commit_conflict("create inventory request", "تعذر إنشاء الطلب.")
        request = self._request(request.id)
        self._notify(
            background,
            self._inventory_staff_user_ids(),
            "طلب جديد من مخزن وسائل الإيضاح",
            f"لديك طلب جديد رقم {request.id}.",
            f"inventory-request-{request.id}",
        )
        return self._request_out(request)

    def approve_request(
        self,
        request_id: int,
        data: InventoryRequestApprove | None,
        background: BackgroundTasks | None = None,
    ) -> dict:
        self._ensure_staff()
        initial = self._request(request_id)
        items = self._lock_items(
            [line.item_id for line in initial.lines if line.item_id is not None]
        )
        request = self._lock_request(request_id)
        if request.status != InvRequestStatus.PENDING:
            raise HTTPException(
                status_code=409, detail="لا يمكن قبول الطلب في حالته الحالية."
            )
        lines = (
            self._request_lines_query(request.id)
            .order_by(InventoryRequestLine.item_id, InventoryRequestLine.id)
            .with_for_update()
            .all()
        )
        requested_values = {
            row.line_id: row.qty_approved for row in data.lines
        } if data is not None and data.lines is not None else {}
        line_ids = {line.id for line in lines}
        if any(line_id not in line_ids for line_id in requested_values):
            raise HTTPException(status_code=422, detail="سطر الطلب غير تابع لهذا الطلب.")
        # سطر «صنف مش موجود» لو لقينا صنف نشط بنفس الاسم بنربطه بيه، وإلا
        # بيفضل جديد وبيتعمل له صنف وقت القبول.
        for line in lines:
            if line.item_id is None and line.requested_name:
                match = self._find_item_by_name(line.requested_name)
                if match is not None:
                    line.item_id = match.id
        missing = [
            line.item_id
            for line in lines
            if line.item_id is not None and line.item_id not in items
        ]
        if missing:
            items.update(self._lock_items(missing))
        approved_values: dict[int, int] = {}
        desired: dict[int, int] = {}
        for line in lines:
            quantity = requested_values.get(line.id, line.qty_requested)
            if quantity > line.qty_requested:
                raise HTTPException(
                    status_code=422,
                    detail=f"الكمية المقبولة لا يمكن أن تتجاوز المطلوبة في السطر {line.id}.",
                )
            approved_values[line.id] = quantity
            if line.item_id is not None:
                desired[line.item_id] = desired.get(line.item_id, 0) + quantity
        # الطلب نفسه محجوز (معلّق) — بنستثنيه عشان مايتحسبش مرتين.
        reserved = self._reserved_by_items(
            list(items), exclude_request_id=request.id
        )
        shortages = self._availability_shortages(items, reserved, desired)
        if shortages:
            raise HTTPException(
                status_code=409,
                detail={"message": "الرصيد المتاح لا يكفي لقبول الطلب.", "shortages": shortages},
            )
        for line in lines:
            quantity = approved_values[line.id]
            if line.item_id is None and quantity > 0:
                # صنف جديد: بيتضاف للأصناف، والكمية المقبولة بتتسجل كوارد.
                item = self._create_item_from_line(line, quantity, request.id)
                line.item_id = item.id
            line.qty_approved = quantity
        request.status = (
            InvRequestStatus.APPROVED
            if any(line.qty_approved and line.qty_approved > 0 for line in lines)
            else InvRequestStatus.REJECTED
        )
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id
        request.reject_reason = (
            "تم رفض جميع الأصناف."
            if request.status == InvRequestStatus.REJECTED
            else None
        )
        self._commit_conflict("approve inventory request", "تعذر قبول الطلب.")
        self._notify(
            background,
            [request.requested_by],
            "تم تحديث طلب المخزن",
            f"تم اتخاذ قرار بشأن طلبك رقم {request.id}.",
            f"inventory-request-{request.id}",
        )
        return self._request_out(self._request(request.id))

    def _find_item_by_name(self, name: str) -> InventoryItem | None:
        return (
            scope_church(self.db.query(InventoryItem), InventoryItem, self.user)
            .filter(
                InventoryItem.church_id == self.church_id(),
                InventoryItem.is_active.is_(True),
                func.lower(InventoryItem.name) == name.strip().lower(),
            )
            .first()
        )

    def _create_item_from_line(
        self, line: InventoryRequestLine, qty: int, request_id: int
    ) -> InventoryItem:
        """صنف مطلوب مش موجود في المخزن: بيتضاف، وكميته المقبولة بتتسجل وارد."""
        item = InventoryItem(
            church_id=self.church_id(),
            category_id=line.requested_category_id,
            name=(line.requested_name or "صنف جديد").strip(),
            unit=(line.requested_unit or "قطعة").strip(),
            is_returnable=True,
            qty_on_hand=0,
        )
        self.db.add(item)
        self.db.flush()
        self._apply_movement(
            item,
            InvMovementType.IN,
            qty,
            note=f"وارد مع قبول طلب #{request_id}",
        )
        return item

    def reject_request(
        self,
        request_id: int,
        data: InventoryRequestReject | None,
        background: BackgroundTasks | None = None,
    ) -> dict:
        self._ensure_staff()
        request = self._lock_request(request_id)
        if request.status != InvRequestStatus.PENDING:
            raise HTTPException(
                status_code=409, detail="لا يمكن رفض الطلب في حالته الحالية."
            )
        request.status = InvRequestStatus.REJECTED
        request.reject_reason = data.reason.strip() if data and data.reason else None
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id
        self._commit_conflict("reject inventory request", "تعذر رفض الطلب.")
        self._notify(
            background,
            [request.requested_by],
            "تم رفض طلب المخزن",
            f"تم رفض طلبك رقم {request.id}.",
            f"inventory-request-{request.id}",
        )
        return self._request_out(self._request(request.id))

    def cancel_request(self, request_id: int) -> dict:
        self._ensure_reader()
        request = self._lock_request(request_id)
        staff = is_inventory_staff(self.db, self.user, request.church_id)
        if not staff and request.requested_by != self.user_id:
            raise HTTPException(status_code=404, detail="الطلب غير موجود.")
        if request.status not in (
            InvRequestStatus.PENDING,
            InvRequestStatus.APPROVED,
        ):
            raise HTTPException(
                status_code=409, detail="لا يمكن إلغاء الطلب في حالته الحالية."
            )
        request_lines = self._request_lines_query(request.id).all()
        if request.status == InvRequestStatus.APPROVED and any(
            line.qty_issued > 0 for line in request_lines
        ):
            raise HTTPException(
                status_code=409,
                detail="لا يمكن إلغاء طلب تم تسليم جزء منه أو كله.",
            )
        request.status = InvRequestStatus.CANCELLED
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id if staff else None
        commit(self.db, f"cancel inventory request id={request_id}")
        return self._request_out(self._request(request.id))

    def close_request(self, request_id: int) -> dict:
        self._ensure_staff()
        request = self._lock_request(request_id)
        if request.status != InvRequestStatus.APPROVED:
            raise HTTPException(
                status_code=409, detail="لا يمكن إغلاق الطلب في حالته الحالية."
            )
        request.status = InvRequestStatus.COMPLETED
        request.decided_at = datetime.now(CAIRO)
        request.decided_by = self.user_id
        commit(self.db, f"close inventory request id={request_id}")
        return self._request_out(self._request(request.id))
