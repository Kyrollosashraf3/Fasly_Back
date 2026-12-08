"""inventory: issue service methods."""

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

class InventoryIssueMixin:
    def list_issues(
        self,
        *,
        person_id: int | None,
        request_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict]:
        self._ensure_staff()
        self._validate_date_range(date_from, date_to)
        query = self._issue_query()
        if person_id is not None:
            self._person(person_id)
            query = query.filter(InventoryIssue.issued_to_person_id == person_id)
        if request_id is not None:
            request = self._request(request_id)
            query = query.filter(InventoryIssue.request_id == request.id)
        if date_from is not None:
            query = query.filter(
                InventoryIssue.issued_at >= self._day_start(date_from)
            )
        if date_to is not None:
            query = query.filter(
                InventoryIssue.issued_at
                < self._day_start(date_to + timedelta(days=1))
            )
        rows = query.order_by(
            InventoryIssue.issued_at.desc(), InventoryIssue.id.desc()
        ).all()
        return [self._issue_out(row) for row in rows]

    def get_issue(self, issue_id: int) -> dict:
        self._ensure_staff()
        return self._issue_out(self._issue(issue_id))

    def create_issue(
        self, data: InventoryIssueCreate
    ) -> dict:
        self._ensure_staff()
        recipient = self._person(data.issued_to_person_id)
        self._ensure_non_boy_assignment(recipient.id)
        today = datetime.now(CAIRO).date()
        if data.expected_return_date is not None and data.expected_return_date < today:
            raise HTTPException(
                status_code=422,
                detail="تاريخ الإرجاع المتوقع لا يمكن أن يكون قبل النهارده.",
            )

        initial_request = (
            self._request(data.request_id) if data.request_id is not None else None
        )
        if initial_request is not None and initial_request.status != InvRequestStatus.APPROVED:
            raise HTTPException(
                status_code=409, detail="لا يمكن التسليم إلا من طلب مقبول."
            )
        items = self._lock_items([line.item_id for line in data.lines])

        request = None
        request_lines: dict[int, InventoryRequestLine] = {}
        if data.request_id is not None:
            request = (
                scope_church(
                    self.db.query(InventoryRequest),
                    InventoryRequest,
                    self.user,
                )
                .filter(
                    InventoryRequest.id == data.request_id,
                    InventoryRequest.church_id == self.church_id(),
                )
                .with_for_update()
                .first()
            )
            if request is None:
                raise HTTPException(status_code=404, detail="الطلب غير موجود.")
            if request.status != InvRequestStatus.APPROVED:
                raise HTTPException(
                    status_code=409, detail="لا يمكن التسليم إلا من طلب مقبول."
                )
            request_rows = (
                self._request_lines_query(request.id)
                .order_by(InventoryRequestLine.item_id, InventoryRequestLine.id)
                .with_for_update()
                .all()
            )
            request_lines = {row.item_id: row for row in request_rows}

        line_data: list[tuple[Any, InventoryItem, InventoryRequestLine | None]] = []
        reserved = self._reserved_by_items(list(items))
        for line in data.lines:
            item = items[line.item_id]
            request_line = None
            if request is not None:
                request_line = request_lines.get(line.item_id)
                if (
                    request_line is None
                    or (
                        line.request_line_id is not None
                        and request_line.id != line.request_line_id
                    )
                ):
                    raise HTTPException(
                        status_code=422,
                        detail=f"سطر الصنف «{item.name}» غير تابع للطلب.",
                    )
                approved = request_line.qty_approved or 0
                if line.qty > approved - request_line.qty_issued:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"الكمية المتبقية في طلب الصنف «{item.name}» "
                            f"هي {max(approved - request_line.qty_issued, 0)}."
                        ),
                    )
                if line.qty > item.qty_on_hand:
                    raise HTTPException(
                        status_code=409,
                        detail=f"الرصيد مش كفاية للصنف «{item.name}».",
                    )
            else:
                if line.request_line_id is not None:
                    raise HTTPException(
                        status_code=422,
                        detail="لا يمكن ربط سطر طلب بتسليم مباشر.",
                    )
                available = item.qty_on_hand - reserved.get(item.id, 0)
                if line.qty > available:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"الرصيد المتاح للصنف «{item.name}» بعد حجز الطلبات "
                            f"هو {available}."
                        ),
                    )
            line_data.append((line, item, request_line))

        issue = InventoryIssue(
            church_id=self.church_id(),
            issued_to_person_id=recipient.id,
            issued_by=self.user_id,
            request_id=request.id if request is not None else None,
            expected_return_date=data.expected_return_date,
            note=data.note,
        )
        self.db.add(issue)
        self.db.flush()
        for line, item, request_line in line_data:
            issue_line = InventoryIssueLine(
                issue_id=issue.id,
                item_id=item.id,
                request_line_id=request_line.id if request_line is not None else None,
                qty=line.qty,
                is_returnable=(
                    item.is_returnable
                    if line.is_returnable is None
                    else line.is_returnable
                ),
            )
            self.db.add(issue_line)
            self.db.flush()
            self._apply_movement(
                item,
                InvMovementType.OUT,
                -line.qty,
                note=data.note,
                issue_line_id=issue_line.id,
                person_id=recipient.id,
            )
            if request_line is not None:
                request_line.qty_issued += line.qty
        if request is not None:
            self._complete_request_if_issued(request)
        self._commit_conflict(
            "create inventory issue",
            "الرصيد مش كفاية أو تغيرت حالة الطلب أثناء التسليم.",
        )
        return self._issue_out(self._issue(issue.id))

    def return_issue(
        self, issue_id: int, data: InventoryIssueReturn
    ) -> dict:
        self._ensure_staff()
        initial = self._issue(issue_id)
        item_ids = [line.item_id for line in initial.lines]
        items = self._lock_items(item_ids, active_only=False)
        issue = (
            scope_church(
                self.db.query(InventoryIssue),
                InventoryIssue,
                self.user,
            )
            .filter(
                InventoryIssue.id == issue_id,
                InventoryIssue.church_id == self.church_id(),
            )
            .with_for_update()
            .first()
        )
        if issue is None:
            raise HTTPException(status_code=404, detail="سجل التسليم غير موجود.")
        if issue.voided_at is not None:
            raise HTTPException(status_code=409, detail="التسليم ملغي بالفعل.")
        lines = (
            self._issue_lines_query(issue.id)
            .order_by(InventoryIssueLine.item_id, InventoryIssueLine.id)
            .with_for_update()
            .all()
        )
        by_id = {line.id: line for line in lines}
        if data.returned_by_person_id is not None:
            returner = self._person(data.returned_by_person_id)
            self._ensure_non_boy_assignment(returner.id)
            returned_by = returner.id
        else:
            returned_by = issue.issued_to_person_id
        for entry in data.lines:
            line = by_id.get(entry.issue_line_id)
            if line is None:
                raise HTTPException(
                    status_code=404, detail="سطر التسليم غير موجود."
                )
            if not line.is_returnable:
                raise HTTPException(
                    status_code=409, detail="هذا الصنف غير قابل للاسترجاع."
                )
            remaining = line.qty - line.qty_returned - line.qty_lost
            quantity = entry.qty_returned + entry.qty_lost
            if quantity > remaining:
                raise HTTPException(
                    status_code=409,
                    detail=f"المتبقي للسطر {line.id} هو {remaining} فقط.",
                )
            line.qty_returned += entry.qty_returned
            line.qty_lost += entry.qty_lost
            if entry.qty_returned:
                self._apply_movement(
                    items[line.item_id],
                    InvMovementType.RETURN,
                    entry.qty_returned,
                    note=entry.note,
                    issue_line_id=line.id,
                    person_id=returned_by,
                )
        self._commit_conflict("return inventory issue", "تعذر تسجيل الاستلام.")
        return self._issue_out(self._issue(issue.id))

    def void_issue(self, issue_id: int, data: InventoryIssueVoid) -> dict:
        self._ensure_staff()
        initial = self._issue(issue_id)
        items = self._lock_items(
            [line.item_id for line in initial.lines], active_only=False
        )
        issue = (
            scope_church(
                self.db.query(InventoryIssue),
                InventoryIssue,
                self.user,
            )
            .filter(
                InventoryIssue.id == issue_id,
                InventoryIssue.church_id == self.church_id(),
            )
            .with_for_update()
            .first()
        )
        if issue is None:
            raise HTTPException(status_code=404, detail="سجل التسليم غير موجود.")
        if issue.voided_at is not None:
            raise HTTPException(status_code=409, detail="التسليم ملغي بالفعل.")
        lines = (
            self._issue_lines_query(issue.id)
            .order_by(InventoryIssueLine.item_id, InventoryIssueLine.id)
            .with_for_update()
            .all()
        )
        self._assert_issue_voidable(lines)
        for line in lines:
            self._apply_movement(
                items[line.item_id],
                InvMovementType.IN,
                line.qty,
                note=f"إلغاء تسليم: {data.reason.strip()}",
                issue_line_id=line.id,
                person_id=issue.issued_to_person_id,
            )
            if line.request_line_id is not None:
                request_line = (
                    self._request_lines_query(issue.request_id)
                    .filter(InventoryRequestLine.id == line.request_line_id)
                    .with_for_update()
                    .first()
                )
                if request_line is not None:
                    request_line.qty_issued = max(
                        0, request_line.qty_issued - line.qty
                    )
        if issue.request_id is not None:
            request = (
                scope_church(
                    self.db.query(InventoryRequest),
                    InventoryRequest,
                    self.user,
                )
                .filter(
                    InventoryRequest.id == issue.request_id,
                    InventoryRequest.church_id == self.church_id(),
                )
                .with_for_update()
                .first()
            )
            if (
                request is not None
                and request.status == InvRequestStatus.COMPLETED
            ):
                request.status = InvRequestStatus.APPROVED
                request.decided_at = datetime.now(CAIRO)
                request.decided_by = self.user_id
        issue.voided_at = datetime.now(CAIRO)
        issue.voided_by = self.user_id
        issue.void_reason = data.reason.strip()
        self._commit_conflict("void inventory issue", "تعذر إلغاء التسليم.")
        return self._issue_out(self._issue(issue.id))
