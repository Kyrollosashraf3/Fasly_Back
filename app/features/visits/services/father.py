"""visits: father service methods."""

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

class VisitFatherMixin:
    def list_fathers(self) -> list[dict[str, Any]]:
        return [
            {"father_id": row.id, "father_name": row.person.full_name}
            for row in self._father_query().order_by(UserAssignment.id).all()
        ]
