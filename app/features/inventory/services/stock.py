"""inventory: stock service methods."""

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

class InventoryStockMixin:
    def stock_in(self, data: InventoryStockIn) -> list[dict]:
        self._ensure_staff()
        location = (
            self._location(data.location_id)
            if data.location_id is not None
            else None
        )
        items = self._lock_items([line.item_id for line in data.lines])
        movements = []
        for line in data.lines:
            item = items[line.item_id]
            movements.append(
                self._apply_movement(
                    item,
                    InvMovementType.IN,
                    line.qty,
                    note=data.note,
                    location_id=location.id if location is not None else None,
                )
            )
            # آخر مكان اتخزنت فيه البضاعة بيتسجل على الصنف نفسه كمان.
            if location is not None:
                item.location_id = location.id
        if location is None and not movements:
            raise HTTPException(status_code=422, detail="ضيف صنف وكمية للحركة.")
        self._commit_conflict("inventory stock-in", "تعذر تسجيل حركة المخزون.")
        for movement in movements:
            self.db.refresh(movement)
        return [self._movement_out(row) for row in movements]

    def adjust_item(self, item_id: int, data: InventoryAdjust) -> dict:
        self._ensure_staff()
        item = self._lock_items([item_id])[item_id]
        delta = data.new_qty - item.qty_on_hand
        if delta == 0:
            raise HTTPException(
                status_code=422, detail="الرصيد الجديد مطابق للحالي ولا يحتاج حركة."
            )
        movement = self._apply_movement(
            item, InvMovementType.ADJUST, delta, note=data.reason.strip()
        )
        self._commit_conflict("adjust inventory item", "تعذر تسجيل التسوية.")
        self.db.refresh(movement)
        return self._movement_out(movement)

    def write_off_item(self, item_id: int, data: InventoryWriteOff) -> dict:
        self._ensure_staff()
        item = self._lock_items([item_id])[item_id]
        movement = self._apply_movement(
            item,
            InvMovementType.WRITE_OFF,
            -data.qty,
            note=data.reason.strip(),
        )
        self._commit_conflict("write off inventory item", "الرصيد مش كفاية للإتلاف.")
        self.db.refresh(movement)
        return self._movement_out(movement)

    def list_movements(
        self,
        *,
        item_id: int | None,
        movement_type: InvMovementType | None,
        person_id: int | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[dict]:
        self._ensure_staff()
        self._validate_date_range(date_from, date_to)
        query = scope_church(
            self.db.query(InventoryMovement)
            .join(InventoryItem, InventoryItem.id == InventoryMovement.item_id)
            .options(
                joinedload(InventoryMovement.item),
                joinedload(InventoryMovement.person),
                joinedload(InventoryMovement.creator).joinedload(User.person),
            ),
            InventoryMovement,
            self.user,
        ).filter(InventoryMovement.church_id == self.church_id())
        if item_id is not None:
            self._item(item_id, active_only=False)
            query = query.filter(InventoryMovement.item_id == item_id)
        if movement_type is not None:
            query = query.filter(InventoryMovement.type == movement_type)
        if person_id is not None:
            self._person(person_id)
            query = query.filter(InventoryMovement.person_id == person_id)
        if date_from is not None:
            query = query.filter(
                InventoryMovement.created_at >= self._day_start(date_from)
            )
        if date_to is not None:
            query = query.filter(
                InventoryMovement.created_at < self._day_start(date_to + timedelta(days=1))
            )
        rows = query.order_by(
            InventoryMovement.created_at.desc(), InventoryMovement.id.desc()
        ).all()
        return [self._movement_out(row) for row in rows]
