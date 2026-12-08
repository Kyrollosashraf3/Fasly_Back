"""inventory: item service methods."""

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

class InventoryItemMixin:
    def _ensure_unique_item_name(
        self, name: str, *, exclude_id: int | None = None
    ) -> None:
        query = scope_church(
            self.db.query(InventoryItem.id), InventoryItem, self.user
        ).filter(
            InventoryItem.church_id == self.church_id(),
            InventoryItem.is_active.is_(True),
            func.lower(InventoryItem.name) == name.strip().lower(),
        )
        if exclude_id is not None:
            query = query.filter(InventoryItem.id != exclude_id)
        if query.first() is not None:
            raise HTTPException(
                status_code=409, detail="يوجد صنف نشط بالاسم نفسه."
            )

    def create_item(self, data: InventoryItemCreate) -> dict:
        self._ensure_staff()
        name = data.name.strip()
        self._ensure_unique_item_name(name)
        if data.category_id is not None:
            self._category(data.category_id)
        if data.location_id is not None:
            self._location(data.location_id)
        item = InventoryItem(
            church_id=self.church_id(),
            category_id=data.category_id,
            name=name,
            description=data.description,
            unit=data.unit.strip(),
            is_returnable=data.is_returnable,
            low_stock_threshold=data.low_stock_threshold,
            location=data.location,
            location_id=data.location_id,
            qty_on_hand=0,
        )
        self.db.add(item)
        try:
            self.db.flush()
            if data.initial_qty > 0:
                self._apply_movement(
                    item,
                    InvMovementType.IN,
                    data.initial_qty,
                    note="رصيد افتتاحي",
                )
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=409, detail="يوجد صنف نشط بالاسم نفسه."
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        self.db.refresh(item)
        return self._item_detail(item)

    def _item_detail(self, item: InventoryItem) -> dict:
        reserved = self._reserved(item.id)
        category_names = self._category_names(
            [item.category_id] if item.category_id is not None else []
        )
        return self._item_data(
            item, reserved, category_names.get(item.category_id)
        )

    def list_items(
        self,
        *,
        q: str | None,
        category_id: int | None,
        returnable: bool | None,
        low_stock: bool | None,
        available_only: bool,
    ) -> list[dict]:
        self._ensure_reader()
        query = scope_church(
            self.db.query(InventoryItem), InventoryItem, self.user
        ).filter(
            InventoryItem.church_id == self.church_id(),
            InventoryItem.is_active.is_(True),
        )
        if q:
            query = query.filter(InventoryItem.name.ilike(f"%{q.strip()}%"))
        if category_id is not None:
            self._category(category_id)
            query = query.filter(InventoryItem.category_id == category_id)
        if returnable is not None:
            query = query.filter(InventoryItem.is_returnable.is_(returnable))
        items = query.order_by(InventoryItem.name, InventoryItem.id).all()
        reserved = self._reserved_by_items([item.id for item in items])
        category_names = self._category_names(
            [item.category_id for item in items if item.category_id is not None]
        )
        result = []
        for item in items:
            item_data = self._item_data(
                item,
                reserved.get(item.id, 0),
                category_names.get(item.category_id),
            )
            if low_stock is True and not item_data["is_low"]:
                continue
            if low_stock is False and item_data["is_low"]:
                continue
            if available_only and item_data["available"] <= 0:
                continue
            result.append(item_data)
        return result

    def get_item(self, item_id: int) -> dict:
        self._ensure_reader()
        return self._item_detail(self._item(item_id))

    def update_item(self, item_id: int, data: InventoryItemUpdate) -> dict:
        self._ensure_staff()
        item = self._item(item_id)
        fields = data.model_dump(exclude_unset=True)
        if "name" in fields and fields["name"] is not None:
            fields["name"] = fields["name"].strip()
            self._ensure_unique_item_name(fields["name"], exclude_id=item.id)
        if "category_id" in fields and fields["category_id"] is not None:
            self._category(fields["category_id"])
        if fields.get("location_id") is not None:
            self._location(fields["location_id"])
        for field, value in fields.items():
            if field == "unit" and value is not None:
                value = value.strip()
            setattr(item, field, value)
        self._commit_conflict("update inventory item", "يوجد صنف نشط بالاسم نفسه.")
        self.db.refresh(item)
        return self._item_detail(item)

    def delete_item(self, item_id: int) -> None:
        self._ensure_staff()
        item = self._lock_items([item_id])[item_id]
        if self._reserved(item.id) > 0:
            raise HTTPException(
                status_code=409,
                detail="لا يمكن حذف صنف عليه طلبات مقبولة لم تُسلّم بالكامل.",
            )
        item.is_active = False
        commit(self.db, f"soft delete inventory item id={item_id}")
