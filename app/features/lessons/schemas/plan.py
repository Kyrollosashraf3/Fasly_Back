"lessons schemas: plan."

from __future__ import annotations
from datetime import date as DateType, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.features.lessons.models.lesson import LessonKind

WEEKDAY_DEFAULT = 5  # الجمعة
SORT_ORDER_CONSTANT = 0
SORT_ORDER_OTHER = 100

from app.features.image.schemas.image import ImageOut

from .mission import MissionOut

class ReorderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_id: int
    date: DateType
    ordered_ids: list[int] = Field(min_length=1)

class PlanItemOut(BaseModel):
    assign_id: int
    lesson_id: int
    kind: LessonKind
    type: str
    address: str
    description: str | None = None
    reference: str | None = None
    date: DateType
    minutes: int | None = None
    sort_order: int
    is_skipped: bool
    is_active: bool
    missions: list[MissionOut] = Field(default_factory=list)
    needs_servants: bool = False
    created_by_name: str | None = None
    files: list[ImageOut] = Field(default_factory=list)

class OverviewItemOut(BaseModel):
    class_id: int
    class_name: str | None = None
    segments: int
    without_servants: int
