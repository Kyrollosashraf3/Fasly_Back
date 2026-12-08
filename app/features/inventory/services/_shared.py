"""inventory: module-level helpers shared by every service mixin."""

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

logger = get_logger(__name__)
CAIRO = ZoneInfo("Africa/Cairo")
ACTIVE_RESERVATION_STATUS = InvRequestStatus.APPROVED
#: الحالات اللي بتحجز من المتاح: المعلّق (الكمية المطلوبة) والمقبول (المتبقي
#: بعد التسليم). المرفوض والملغي والمكتمل مش محجوزين.
RESERVATION_STATUSES = (InvRequestStatus.PENDING, InvRequestStatus.APPROVED)

def send_inventory_notification(
    church_id: int,
    user_ids: list[int],
    title: str,
    body: str,
    tag: str,
) -> None:
    """Write bell messages and push asynchronously; notification errors are nonfatal."""
    db = SessionLocal()
    try:
        user_ids = sorted(set(user_ids))
        recipients = {
            user_id
            for (user_id,) in db.query(User.id)
            .filter(User.id.in_(user_ids or [-1]), User.church_id == church_id)
            .all()
        }
        if not recipients:
            return
        log = NotificationLog(
            church_id=church_id,
            kind="inventory",
            title=title,
            body=body,
            link="#/inventory",
            audience="all",
        )
        db.add(log)
        db.flush()
        db.add_all(
            [
                NotificationInbox(
                    church_id=church_id,
                    user_id=user_id,
                    log_id=log.id,
                    kind="inventory",
                    title=title,
                    body=body,
                    link="#/inventory",
                )
                for user_id in recipients
            ]
        )
        db.commit()
        devices = (
            db.query(PushDevice)
            .filter(
                PushDevice.church_id == church_id,
                PushDevice.user_id.in_(recipients),
            )
            .all()
        )
        sent, failed = deliver(
            db, devices, title, body, link="#/inventory", tag=tag
        )
        log.sent, log.failed = sent, failed
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not send inventory notification")
    finally:
        db.close()
