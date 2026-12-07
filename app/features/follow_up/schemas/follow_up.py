from datetime import date, datetime

from pydantic import BaseModel, Field

from app.models.enums import FollowEnum
from app.schemas.base import ORMResponse


class FollowUpCreate(BaseModel):
    """One follow-up contact with a boy **or** a servant.

    ``teacher_assignment_id`` is the assignment of the servant/amin who made
    the contact (the visitor). ``boy_assignment_id`` is the assignment of the
    person being followed up: a ``BOY`` assignment for a boy's visit, or a
    ``TEACHER`` / ``ADMIN`` assignment when a servant is the one being followed
    up. ``class_id`` (historical snapshot) and ``recorded_by`` are stamped
    server-side, so they are absent from the payload.

    The ``teacher_id`` / ``boy_id`` / ``subject_teacher_id`` fields are kept
    for the older clients: the API resolves them to assignments server-side.
    New callers should send the assignment ids only.
    """

    teacher_assignment_id: int | None = None
    boy_assignment_id: int | None = None
    teacher_id: int | None = Field(
        None, description="Legacy boy follow-up: servant who visited"
    )
    boy_id: int | None = Field(
        None, description="Legacy boy follow-up: boy who was followed up"
    )
    subject_teacher_id: int | None = Field(
        None,
        description="Legacy servant follow-up: servant who was followed up",
    )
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
    # Derived from the assignments so the existing screens can keep reading
    # the person ids they always used.
    teacher_id: int | None = None
    boy_id: int | None = None
    subject_teacher_id: int | None = None
    class_id: int | None = None
    action_date: date
    status: FollowEnum
    note: str | None = None
    recorded_by: int | None = None
    created_at: datetime
