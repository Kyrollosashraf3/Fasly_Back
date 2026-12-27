from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.base import ORMResponse

#: Default class names (a fresh installation starts with these). Classes are
#: free text now: every church may name its own classes however it wants.
CLASS_NAMES: tuple[str, ...] = (
    "أولي ابتدائي",
    "تانية ابتدائي",
    "تالتة ابتدائي",
    "رابعة ابتدائي",
    "خامسة ابتدائي",
    "سادسة ابتدائي",
    "أولي اعدادي",
    "تانية اعدادي",
    "تالتة اعدادي",
    "أولي ثانوي",
    "تانية ثانوي",
    "تالتة ثانوي",
    "شباب",
)


def normalise_class_name(value: object) -> object:
    """Collapse whitespace; the name is free text, only non-empty."""
    if not isinstance(value, str):
        return value
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError("class name cannot be empty")
    if len(cleaned) > 100:
        raise ValueError("class name is too long")
    return cleaned


class SchoolClassCreate(BaseModel):
    """One class group for one academic year (e.g. \"أولي ابتدائي\", 2026/2027)."""

    name: str = Field(
        ...,
        max_length=100,
        description="Class name, free text for the church (e.g. أولي ابتدائي)",
        examples=[CLASS_NAMES[0]],
    )
    academic_year: str = Field(
        ..., min_length=4, max_length=20, examples=["2026/2027"]
    )
    church_id: int | None = Field(
        None,
        description="Tenant that owns the class. Tenant users are pinned to their "
        "own church; only the platform owner may pick another one.",
    )
    sort_order: int | None = Field(None, description="ترتيب الفصل في مسار الكنيسة")
    next_class_id: int | None = Field(
        None,
        description="الفصل التالي في الترقية السنوية (نفسه أو فارغ = يفضل مكانه)",
    )
    is_terminal: bool = Field(False, description="آخر محطة (شباب/خريج)")

    @field_validator("name", mode="before")
    @classmethod
    def _check_name(cls, value: object) -> object:
        return normalise_class_name(value)


class SchoolClassUpdate(BaseModel):
    """Partial update - all fields optional."""

    name: str | None = Field(None, max_length=100)
    academic_year: str | None = Field(None, min_length=4, max_length=20)
    sort_order: int | None = None
    next_class_id: int | None = None
    is_terminal: bool | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _check_name(cls, value: object) -> object:
        if value is None:
            return value
        return normalise_class_name(value)


class ClassCurrentYearUpdate(BaseModel):
    """Super admin picks the current academic year for the whole app."""

    academic_year: str = Field(..., min_length=4, max_length=20)


class ClassYearsOut(BaseModel):
    """Available academic years + which one is the effective current year."""

    years: list[str] = []
    current_year: str | None = None


class SchoolClassResponse(ORMResponse):
    id: int
    church_id: int | None = None
    name: str
    academic_year: str
    sort_order: int | None = None
    next_class_id: int | None = None
    is_terminal: bool = False
    created_at: datetime
