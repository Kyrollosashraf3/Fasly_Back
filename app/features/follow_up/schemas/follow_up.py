from datetime import date, datetime

from pydantic import BaseModel, Field

from app.models.enums import FollowEnum
from app.schemas.base import ORMResponse


class FollowUpCreate(BaseModel):
    """One follow-up contact with a boy **or** a servant.

    ``teacher_assignment_id`` is always the ``TEACHER`` assignment of the
    servant who made the contact (the visitor). ``boy_assignment_id`` is the
    assignment of the person being followed up: a ``BOY`` assignment for a
    boy's visit, or a ``TEACHER`` assignment when a servant/class amin is the
    one being followed up. ``class_id`` (historical snapshot) and
    ``recorded_by`` are stamped server-side, so they are absent from the
    payload.
    """

    teacher_assignment_id: int
    boy_assignment_id: int
    status: FollowEnum = Field(..., description="How the person was reached")
    action_date: date | None = Field(None, description="Defaults to today")
    note: str | None = None


class FollowUpUpdate(BaseModel):
    """Partial update - the (visitor, followed-up person, class) identity never
    changes."""

    status: FollowEnum | None = None
    action_date: date | None = None
    note: str | None = None


class FollowUpResponse(ORMResponse):
    id: int
    teacher_assignment_id: int
    boy_assignment_id: int
    class_id: int | None = None
    action_date: date
    status: FollowEnum
    note: str | None = None
    recorded_by: int | None = None
    created_at: datetime
