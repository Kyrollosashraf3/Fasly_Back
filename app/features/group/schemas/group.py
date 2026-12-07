from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.base import ORMResponse


class GroupAssign(BaseModel):
    """Put boys into a servant's follow-up group (they keep any other group)."""

    teacher_id: int
    boy_ids: list[int] = Field(..., min_length=1)


class GroupUnassign(BaseModel):
    """Remove boys from one servant's group, or from every group."""

    boy_ids: list[int] = Field(..., min_length=1)
    teacher_id: int | None = Field(
        None, description="The servant's assignment id; empty = every group."
    )


class GroupResponse(ORMResponse):
    id: int
    teacher_id: int
    boy_id: int
    teacher_assignment_id: int | None = None
    boy_assignment_id: int | None = None
    created_at: datetime
