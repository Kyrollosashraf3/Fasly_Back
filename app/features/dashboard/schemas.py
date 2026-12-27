"""Dashboard helper payloads (competition creation from a dashboard list)."""

from datetime import date

from pydantic import BaseModel, Field


class CompetitionCreate(BaseModel):
    """A class competition created from «المواظبون» or «أعياد الميلاد»."""

    kind: str = Field(..., pattern="^(streak|birthday)$")
    class_id: int
    task_name: str = Field(..., min_length=1, max_length=200)
    value: int = Field(default=50, ge=0)
    boy_ids: list[int] = Field(..., min_length=1)
    action_date: date | None = None
    created_at: date | None = None
