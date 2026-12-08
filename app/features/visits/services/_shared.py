"""visits: module-level helpers shared by every service mixin."""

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

# The ORM model is ``VisitReq``; the services name the request row
# ``VisitRequest``. ``from ._shared import *`` makes this alias available in
# every service mixin.
VisitRequest = VisitReq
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

logger = get_logger(__name__)
CAIRO = ZoneInfo("Africa/Cairo")
ACTIVE_REQUEST_STATUSES = (VisitReqStatus.PENDING, VisitReqStatus.APPROVED)

def send_visit_notification(
    church_id: int,
    user_ids: list[int],
    title: str,
    body: str,
    tag: str,
) -> None:
    """Persist inbox copies and deliver push without affecting the API write."""
    db = SessionLocal()
    try:
        recipients = sorted(set(user_ids))
        existing = {
            user_id
            for (user_id,) in db.query(User.id)
            .filter(User.id.in_(recipients or [-1]), User.church_id == church_id)
            .all()
        }
        if not existing:
            return
        log = NotificationLog(
            church_id=church_id,
            kind="visit",
            title=title,
            body=body,
            link="#/visits",
            audience="all",
            sender_id=None,
        )
        db.add(log)
        db.flush()
        db.add_all(
            [
                NotificationInbox(
                    church_id=church_id,
                    user_id=user_id,
                    log_id=log.id,
                    kind="visit",
                    title=title,
                    body=body,
                    link="#/visits",
                )
                for user_id in existing
            ]
        )
        db.commit()
        devices = (
            db.query(PushDevice)
            .filter(
                PushDevice.church_id == church_id,
                PushDevice.user_id.in_(existing),
            )
            .all()
        )
        sent, failed = deliver(
            db, devices, title, body, link="#/visits", tag=tag
        )
        log.sent, log.failed = sent, failed
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not send visit notification")
    finally:
        db.close()
