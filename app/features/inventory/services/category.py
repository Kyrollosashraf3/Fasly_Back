"""inventory: category service methods."""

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

class InventoryCategoryMixin:
    def list_categories(self) -> list[dict]:
        self._ensure_reader()
        rows = (
            scope_church(
                self.db.query(InventoryCategory), InventoryCategory, self.user
            )
            .filter(InventoryCategory.church_id == self.church_id())
            .order_by(InventoryCategory.name, InventoryCategory.id)
            .all()
        )
        return [
            {"id": row.id, "name": row.name, "created_at": row.created_at}
            for row in rows
        ]

    @staticmethod
    def _category_data(category: InventoryCategory) -> dict:
        return {
            "id": category.id,
            "name": category.name,
            "created_at": category.created_at,
        }

    def create_category(self, data: InventoryCategoryCreate) -> dict:
        self._ensure_staff()
        category = InventoryCategory(
            church_id=self.church_id(), name=data.name.strip()
        )
        self.db.add(category)
        self._commit_conflict("create inventory category", "التصنيف موجود بالفعل.")
        self.db.refresh(category)
        return self._category_data(category)

    def update_category(
        self, category_id: int, data: InventoryCategoryUpdate
    ) -> dict:
        self._ensure_staff()
        category = self._category(category_id)
        if data.name is not None:
            category.name = data.name.strip()
        self._commit_conflict("update inventory category", "التصنيف موجود بالفعل.")
        self.db.refresh(category)
        return self._category_data(category)

    def delete_category(self, category_id: int) -> None:
        self._ensure_staff()
        category = self._category(category_id)
        used = (
            scope_church(
                self.db.query(InventoryItem.id),
                InventoryItem,
                self.user,
            )
            .filter(
                InventoryItem.church_id == self.church_id(),
                InventoryItem.category_id == category.id,
            )
            .first()
        )
        if used is not None:
            raise HTTPException(
                status_code=409,
                detail="لا يمكن حذف تصنيف مرتبط بأصناف. انقل الأصناف أولًا.",
            )
        self.db.delete(category)
        commit(self.db, f"delete inventory category id={category_id}")
