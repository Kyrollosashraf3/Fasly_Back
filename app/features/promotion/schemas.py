from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.base import ORMResponse


class ServiceYearCreate(BaseModel):
    church_id: int | None = None
    name: str = Field(..., min_length=1, max_length=100)
    starts_on: date
    ends_on: date
    is_current: bool = False


class ServiceYearUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    starts_on: date | None = None
    ends_on: date | None = None
    is_current: bool | None = None


class ServiceYearOut(ORMResponse):
    id: int
    church_id: int
    name: str
    starts_on: date
    ends_on: date
    is_current: bool
    created_at: datetime


class PromotionPreviewRequest(BaseModel):
    church_id: int | None = None
    from_year_id: int | None = None
    to_year_id: int | None = None
    from_class_id: int | None = None
    to_class_id: int | None = None


class PromotionPreviewItem(BaseModel):
    assignment_id: int
    person_id: int
    full_name: str
    role_name: str
    from_class_id: int | None = None
    from_class_name: str | None = None
    proposed_class_id: int | None = None
    proposed_class_name: str | None = None
    action: Literal["promote", "stay", "review"]


class PromotionPreviewOut(BaseModel):
    church_id: int
    from_year_id: int | None = None
    to_year_id: int | None = None
    items: list[PromotionPreviewItem]
    summary: dict[str, int]


class PromotionDecision(BaseModel):
    assignment_id: int
    action: Literal["promote", "move", "stay", "close", "year_closed"] = "promote"
    to_class_id: int | None = None


class PromotionCommitRequest(BaseModel):
    church_id: int | None = None
    from_year_id: int | None = None
    to_year_id: int | None = None
    decisions: list[PromotionDecision] = Field(default_factory=list)


class PromotionCommitOut(BaseModel):
    batch_id: int
    closed: int
    created: int
    skipped: int
    items: list[dict] = Field(default_factory=list)


class CloseServantsRequest(BaseModel):
    church_id: int | None = None
    to_year_id: int | None = None
    assignment_ids: list[int] | None = None


class CloseServantsOut(BaseModel):
    batch_id: int
    closed: int


class PromotionBatchOut(ORMResponse):
    id: int
    church_id: int
    kind: str
    action: str
    from_year_id: int | None = None
    to_year_id: int | None = None
    created_by: int | None = None
    total_rows: int
    closed_count: int
    created_count: int
    skipped_count: int
    details: object | None = None
    created_at: datetime
