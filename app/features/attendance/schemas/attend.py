from datetime import date as DateType, datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.base import ORMResponse


class AttendCreate(BaseModel):
    """One person's attendance for one day, through a user assignment.

    ``class_id``, ``church_id`` and ``recorded_by`` are stamped server-side:
    the class is a snapshot of the assignment's class on ``date``, so it is
    never taken from the payload.
    """

    user_assignment_id: int
    present: bool
    liturgy: bool = False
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
    present: bool
    liturgy: bool = False
    note: str | None = None
    recorded_by: int | None = None
    created_at: datetime

    @field_validator("present", "liturgy", mode="before")
    @classmethod
    def _null_flag_is_false(cls, value: object) -> object:
        """Rows stored before the flag column existed hold ``NULL``.

        The column is NOT NULL, but older writes (and the ``liturgy`` column
        being added later) left ``NULL`` behind. A missing tick is «not there»,
        so the response reads it as ``False`` instead of failing validation for
        the whole sheet.
        """
        return False if value is None else value


class AttendItem(BaseModel):
    """One line of the Friday sheet: every assignment of the class."""

    user_assignment_id: int
    present: bool = False
    liturgy: bool = False
    note: str | None = None


class AttendBulkCreate(BaseModel):
    """Copy the class roster and tick the ones who showed up."""

    date: DateType | None = Field(None, description="Defaults to today")
    items: list[AttendItem] = Field(..., min_length=1)
