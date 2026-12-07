from datetime import date as DateType, datetime

from pydantic import BaseModel, Field

from app.schemas.base import ORMResponse


class TeacherCheckCreate(BaseModel):
    """The amin's Friday review of one servant.

    Each flag is TRUE or NULL: tick only what the servant actually did. Sending
    ``false`` is accepted for older clients but is stored as ``NULL`` (no
    fact), and a review with nothing ticked and no note never becomes a row.
    ``class_id`` and ``recorded_by`` are server-stamped (``class_id`` = the
    servant's class on ``date``).
    """

    teacher_id: int
    teacher_assignment_id: int | None = None
    attend: bool | None = Field(None, description="Did he take the attendance?")
    prepare: bool | None = Field(None, description="Did he prepare the lesson?")
    liturgy: bool | None = Field(None, description="Did he attend the liturgy?")
    follow: bool | None = Field(None, description="Did he run his follow-ups?")
    teachers_meeting: bool | None = Field(
        None, description="Did he attend the servants' meeting?"
    )
    date: DateType | None = Field(None, description="Defaults to today")
    note: str | None = None


class TeacherCheckUpdate(BaseModel):
    """Partial update - only the answers and the note can change.

    ``date`` is part of the row's identity (one check per servant per day),
    so it is not editable.
    """

    attend: bool | None = None
    prepare: bool | None = None
    liturgy: bool | None = None
    follow: bool | None = None
    teachers_meeting: bool | None = None
    note: str | None = None


class TeacherCheckResponse(ORMResponse):
    id: int
    teacher_id: int
    teacher_assignment_id: int | None = None
    class_id: int
    date: DateType
    attend: bool | None = None
    prepare: bool | None = None
    liturgy: bool | None = None
    follow: bool | None = None
    teachers_meeting: bool | None = None
    note: str | None = None
    recorded_by: int | None = None
    created_at: datetime


class TeacherCheckItem(BaseModel):
    """One servant's answers inside a whole-class review."""

    teacher_id: int
    teacher_assignment_id: int | None = None
    attend: bool | None = None
    prepare: bool | None = None
    liturgy: bool | None = None
    follow: bool | None = None
    teachers_meeting: bool | None = None
    note: str | None = None


class TeacherCheckBulkCreate(BaseModel):
    """Every servant of the class reviewed in one Friday POST."""

    date: DateType | None = Field(None, description="Defaults to today")
    items: list[TeacherCheckItem] = Field(..., min_length=1)
