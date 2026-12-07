from datetime import date as DateType, datetime

from pydantic import BaseModel, Field

from app.schemas.base import ORMResponse


class AttendCreate(BaseModel):
    """One person's attendance for one day, through a user assignment.

    ``class_id``, ``church_id`` and ``recorded_by`` are stamped server-side:
    the class is a snapshot of the assignment's class on ``date``, so it is
    never taken from the payload.

    The two flags are TRUE or NULL: tick only what happened. Sending ``false``
    is accepted for older clients but is stored as ``NULL`` (no fact), and a
    line with no true flag and no note never becomes a row.
    """

    user_assignment_id: int
    present: bool | None = None
    liturgy: bool | None = None
    date: DateType | None = Field(None, description="Defaults to today")
    note: str | None = None


class AttendUpdate(BaseModel):
    """Only the outcome is editable - assignment/date/class are the row's identity."""

    present: bool | None = None
    liturgy: bool | None = None
    note: str | None = None


class AttendResponse(ORMResponse):
    id: int
    user_assignment_id: int
    class_id: int
    date: DateType
    present: bool | None = None
    liturgy: bool | None = None
    note: str | None = None
    recorded_by: int | None = None
    created_at: datetime


class AttendItem(BaseModel):
    """One line of the Friday sheet: every assignment of the class."""

    user_assignment_id: int
    present: bool | None = None
    liturgy: bool | None = None
    note: str | None = None


class AttendBulkCreate(BaseModel):
    """Copy the class roster and tick the ones who showed up."""

    date: DateType | None = Field(None, description="Defaults to today")
    items: list[AttendItem] = Field(..., min_length=1)
