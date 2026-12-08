"lessons schemas: assignment."

from __future__ import annotations
from datetime import date as DateType, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.features.lessons.models.lesson import LessonKind

WEEKDAY_DEFAULT = 5  # الجمعة
SORT_ORDER_CONSTANT = 0
SORT_ORDER_OTHER = 100

class AssignCreateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_id: int
    date: DateType
    minutes: int | None = Field(None, ge=1)
    sort_order: int | None = None

class AssignOut(BaseModel):
    id: int
    class_id: int
    class_name: str | None = None
    date: DateType
    minutes: int | None = None
    sort_order: int
    is_skipped: bool = False

class AssignSkipOut(BaseModel):
    class_id: int
    date: DateType

class AssignmentsAddOut(BaseModel):
    created: list[AssignOut]
    skipped: list[AssignSkipOut]

class AssignmentsAddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AssignCreateItem] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_items(self):
        seen: set[tuple[int, DateType]] = set()
        for item in self.items:
            key = (item.class_id, item.date)
            if key in seen:
                raise ValueError("لا يمكن تكرار نفس الفصل في نفس اليوم داخل الطلب.")
            seen.add(key)
        return self

class AssignUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: DateType | None = None
    minutes: int | None = Field(None, ge=1)
    sort_order: int | None = None
    is_skipped: bool | None = None
