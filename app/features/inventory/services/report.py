"""inventory: report service methods."""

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

class InventoryReportMixin:
    def outstanding(
        self,
        *,
        person_id: int | None,
        item_id: int | None,
        overdue: bool | None,
        mine: bool | None,
    ) -> list[dict]:
        self._ensure_reader()
        staff = is_inventory_staff(self.db, self.user, self.church_id())
        if item_id is not None:
            self._item(item_id, active_only=False)
        query = (
            self.db.query(InventoryIssueLine, InventoryIssue, InventoryItem, Person)
            .join(InventoryIssue, InventoryIssue.id == InventoryIssueLine.issue_id)
            .join(InventoryItem, InventoryItem.id == InventoryIssueLine.item_id)
            .join(Person, Person.id == InventoryIssue.issued_to_person_id)
        )
        query = scope_church(query, InventoryIssue, self.user).filter(
            InventoryIssue.church_id == self.church_id(),
            InventoryIssue.voided_at.is_(None),
            InventoryIssueLine.is_returnable.is_(True),
            InventoryIssueLine.qty > (
                InventoryIssueLine.qty_returned + InventoryIssueLine.qty_lost
            ),
        )
        if not staff:
            if self.user.person_id is None:
                return []
            if person_id is not None and person_id != self.user.person_id:
                raise HTTPException(status_code=404, detail="سجلات الاسترجاع غير موجودة.")
            query = query.filter(
                InventoryIssue.issued_to_person_id == self.user.person_id
            )
        elif person_id is not None:
            self._person(person_id)
            query = query.filter(InventoryIssue.issued_to_person_id == person_id)
        if mine is True and self.user.person_id is not None:
            query = query.filter(
                InventoryIssue.issued_to_person_id == self.user.person_id
            )
        if item_id is not None:
            query = query.filter(InventoryIssueLine.item_id == item_id)
        today = datetime.now(CAIRO).date()
        if overdue is True:
            query = query.filter(InventoryIssue.expected_return_date < today)
        elif overdue is False:
            query = query.filter(
                or_(
                    InventoryIssue.expected_return_date.is_(None),
                    InventoryIssue.expected_return_date >= today,
                )
            )
        rows = query.order_by(
            InventoryIssue.expected_return_date.asc().nulls_last(),
            InventoryIssue.issued_at.asc(),
            InventoryIssueLine.id.asc(),
        ).all()
        result = []
        for line, issue, item, person in rows:
            remaining = line.qty - line.qty_returned - line.qty_lost
            is_overdue = (
                issue.expected_return_date is not None
                and issue.expected_return_date < today
            )
            result.append(
                {
                    "issue_id": issue.id,
                    "issued_at": issue.issued_at,
                    "person_id": person.id,
                    "person_name": person.full_name,
                    "item_id": item.id,
                    "item_name": item.name,
                    "unit": item.unit,
                    "qty": line.qty,
                    "qty_returned": line.qty_returned,
                    "qty_lost": line.qty_lost,
                    "remaining": remaining,
                    "expected_return_date": issue.expected_return_date,
                    "is_overdue": is_overdue,
                    "days_out": max((today - issue.issued_at.astimezone(CAIRO).date()).days, 0),
                }
            )
        return result

    def summary(self) -> dict:
        self._ensure_staff()
        church_id = self.church_id()
        items = scope_church(
            self.db.query(InventoryItem), InventoryItem, self.user
        ).filter(
            InventoryItem.church_id == church_id,
            InventoryItem.is_active.is_(True),
        )
        items_count = items.count()
        low_stock_count = items.filter(
            InventoryItem.low_stock_threshold.is_not(None),
            InventoryItem.qty_on_hand <= InventoryItem.low_stock_threshold,
        ).count()
        requests = scope_church(
            self.db.query(InventoryRequest), InventoryRequest, self.user
        ).filter(InventoryRequest.church_id == church_id)
        pending_requests = requests.filter(
            InventoryRequest.status == InvRequestStatus.PENDING
        ).count()
        approved_waiting_issue = (
            self.db.query(func.count(func.distinct(InventoryRequest.id)))
            .join(
                InventoryRequestLine,
                InventoryRequestLine.request_id == InventoryRequest.id,
            )
        )
        approved_waiting_issue = scope_church(
            approved_waiting_issue, InventoryRequest, self.user
        ).filter(
            InventoryRequest.church_id == church_id,
            InventoryRequest.status == InvRequestStatus.APPROVED,
            InventoryRequestLine.qty_approved > InventoryRequestLine.qty_issued,
        ).scalar() or 0
        outstanding_query = (
            self.db.query(InventoryIssueLine.id, InventoryIssue.expected_return_date)
            .join(InventoryIssue, InventoryIssue.id == InventoryIssueLine.issue_id)
        )
        outstanding_query = scope_church(
            outstanding_query, InventoryIssue, self.user
        ).filter(
            InventoryIssue.church_id == church_id,
            InventoryIssue.voided_at.is_(None),
            InventoryIssueLine.is_returnable.is_(True),
            InventoryIssueLine.qty
            > InventoryIssueLine.qty_returned + InventoryIssueLine.qty_lost,
        )
        today = datetime.now(CAIRO).date()
        outstanding_lines = outstanding_query.count()
        overdue_lines = outstanding_query.filter(
            InventoryIssue.expected_return_date < today
        ).count()
        return {
            "items_count": items_count,
            "low_stock_count": low_stock_count,
            "pending_requests": pending_requests,
            "approved_waiting_issue": int(approved_waiting_issue),
            "outstanding_lines": outstanding_lines,
            "overdue_lines": overdue_lines,
        }
