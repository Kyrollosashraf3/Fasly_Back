"""عقود موديول الفقرات: المكتبة، التوزيعات، المهام، والخطة."""

from __future__ import annotations

from datetime import date as DateType, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.features.lessons.models.lesson import LessonKind

WEEKDAY_DEFAULT = 5  # الجمعة
SORT_ORDER_CONSTANT = 0
SORT_ORDER_OTHER = 100


# ================================================================= الـ types


class LessonTypesOut(BaseModel):
    defaults: list[str]
    used: list[str]


# ================================================================= lesson in


class AssignCreateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_id: int
    date: DateType
    minutes: int | None = Field(None, ge=1)
    sort_order: int | None = None


class LessonCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: LessonKind
    type: str = Field(min_length=1, max_length=255)
    address: str = Field(min_length=1, max_length=500)
    description: str | None = None
    reference: str | None = Field(None, max_length=255)
    minutes: int | None = Field(None, ge=1)
    sort_order: int | None = None
    weekday: int | None = Field(None, ge=1, le=7)
    is_active: bool = True
    teacher_ids: list[int] = Field(default_factory=list)
    assignments: list[AssignCreateItem] = Field(default_factory=list)

    @field_validator("type", "address")
    @classmethod
    def _required_text(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("النوع والعنوان مطلوبان.")
        return value

    @field_validator("description", "reference")
    @classmethod
    def _optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("teacher_ids")
    @classmethod
    def _unique_teachers(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(int(item) for item in value))

    @model_validator(mode="after")
    def _apply_rules(self):
        if self.kind == LessonKind.CONSTANT:
            if self.assignments:
                raise ValueError(
                    "الفقرات الثابتة بتتوزع تلقائيًا كل أسبوع؛ استخدم الفقرة المتحركة للتوزيع اليدوي."
                )
            if self.weekday is None:
                self.weekday = WEEKDAY_DEFAULT
        else:
            if self.weekday is not None:
                raise ValueError("يوم الأسبوع للفقرات الثابتة فقط.")
            if self.kind == LessonKind.ONCE and not self.assignments:
                raise ValueError("فقرة المرة الواحدة لازم يكون لها توزيع واحد على الأقل.")
        if self.sort_order is None:
            self.sort_order = (
                SORT_ORDER_CONSTANT
                if self.kind == LessonKind.CONSTANT
                else SORT_ORDER_OTHER
            )
        seen: set[tuple[int, DateType]] = set()
        for item in self.assignments:
            key = (item.class_id, item.date)
            if key in seen:
                raise ValueError("لا يمكن تكرار نفس الفصل في نفس اليوم داخل الطلب.")
            seen.add(key)
        return self


class LessonUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str | None = Field(None, min_length=1, max_length=255)
    address: str | None = Field(None, min_length=1, max_length=500)
    description: str | None = None
    reference: str | None = Field(None, max_length=255)
    minutes: int | None = Field(None, ge=1)
    sort_order: int | None = None
    weekday: int | None = Field(None, ge=1, le=7)
    is_active: bool | None = None

    @field_validator("type", "address")
    @classmethod
    def _required_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("النوع والعنوان مطلوبان.")
        return value

    @field_validator("description", "reference")
    @classmethod
    def _optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


# ================================================================ lesson out


class AssignOut(BaseModel):
    id: int
    class_id: int
    class_name: str | None = None
    date: DateType
    minutes: int | None = None
    sort_order: int
    is_skipped: bool = False


class LessonOut(BaseModel):
    id: int
    church_id: int
    kind: LessonKind
    type: str
    address: str
    description: str | None = None
    reference: str | None = None
    minutes: int | None = None
    sort_order: int
    weekday: int | None = None
    is_active: bool
    created_by: int | None = None
    created_by_name: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    assignments: list[AssignOut] = Field(default_factory=list)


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


# =================================================================== missions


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


# ===================================================================== plan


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


class OverviewItemOut(BaseModel):
    class_id: int
    class_name: str | None = None
    segments: int
    without_servants: int
