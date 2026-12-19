"lessons schemas: mission."

from __future__ import annotations
from datetime import date as DateType, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.features.image.schemas.image import ImageOut
from app.features.lessons.models.lesson import LessonKind

WEEKDAY_DEFAULT = 5  # الجمعة
SORT_ORDER_CONSTANT = 0
SORT_ORDER_OTHER = 100

class MissionsReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    teacher_ids: list[int] = Field(default_factory=list)

    @field_validator("teacher_ids")
    @classmethod
    def _unique_teachers(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(int(item) for item in value))

class MissionOut(BaseModel):
    id: int
    teacher_id: int
    teacher_name: str | None = None

class MissionRowOut(BaseModel):
    id: int
    assign_id: int
    teacher_id: int
    teacher_name: str | None = None
    class_id: int
    class_name: str | None = None
    date: DateType
    kind: LessonKind
    type: str
    address: str

class MyMissionOut(BaseModel):
    mission_id: int
    assign_id: int
    date: DateType
    class_id: int
    class_name: str | None = None
    kind: LessonKind
    type: str
    address: str
    minutes: int | None = None
    co_servants: list[str] = Field(default_factory=list)
    files: list[ImageOut] = Field(default_factory=list)
