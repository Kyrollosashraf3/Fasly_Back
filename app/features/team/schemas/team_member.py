from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class TeamMemberCreate(BaseModel):
    team_id: int
    assignment_id: int


class TeamMemberBulkCreate(BaseModel):
    team_id: int
    assignment_ids: list[int] = Field(min_length=1)


class TeamMemberUpdate(BaseModel):
    team_id: int | None = None
    assignment_id: int | None = None


class TeamMemberUnassign(BaseModel):
    team_id: int | None = None
    assignment_ids: list[int] = Field(min_length=1)


class TeamMemberResponse(BaseModel):
    id: int
    team_id: int
    team_name: str
    assignment_id: int
    person_id: int
    person_name: str
    role_name: str
    member_type: Literal["boy", "teacher"]
    class_id: int | None
    created_at: datetime | None = None