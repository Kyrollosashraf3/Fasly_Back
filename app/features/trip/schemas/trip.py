from datetime import date

from pydantic import BaseModel, Field, field_validator

from app.schemas.base import ORMResponse


class TripCreate(BaseModel):
    """رحلة جديدة: اسم، قيمة اشتراك، فصل، وتاريخ التسجيل."""

    name: str = Field(
        ...,
        max_length=200,
        description="اسم الرحلة",
        examples=["رحلة دير القديس"],
    )
    cost: int = Field(
        ...,
        ge=0,
        description="قيمة الاشتراك بالجنيه لكل ولد",
        examples=[50],
    )
    class_id: int | None = Field(
        None, description="الفصل الأساسي للرحلة، ويُستخدم كافتراضي إذا لم تُرسل class_ids"
    )
    class_ids: list[int] | None = Field(
        None, description="الفصول المستهدفة بالرحلة"
    )
    target_type: str = Field(
        "boy", description="نوع المستهدف: boy أو teacher"
    )
    created_at: date | None = Field(
        None,
        description="تاريخ التسجيل - إذا لم يُرسل يعتمد تاريخ اليوم",
    )
    status: str | None = Field(
        'active',
        description="حالة الرحلة: active أو inactive",
    )

    @field_validator("status", mode="before")
    @classmethod
    def _validate_status(cls, value: object) -> object:
        if value is None:
            return 'active'
        v = str(value).strip().lower()
        if v not in ('active', 'inactive'):
            return 'active'
        return v

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or value
        return value

    @field_validator("target_type", mode="before")
    @classmethod
    def _validate_target_type(cls, value: object) -> str:
        target_type = str(value or "boy").strip().lower()
        if target_type not in ("boy", "teacher"):
            raise ValueError("target_type must be 'boy' or 'teacher'.")
        return target_type


class TripUpdate(BaseModel):
    """تعديل جزئي للرحلة - كل الحقول اختيارية."""

    name: str | None = Field(None, max_length=200)
    cost: int | None = Field(None, ge=0)
    class_id: int | None = None
    class_ids: list[int] | None = None
    target_type: str | None = None
    created_at: date | None = None
    status: str | None = Field(None, description="active أو inactive")

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or value
        return value

    @field_validator("status", mode="before")
    @classmethod
    def _validate_status(cls, value: object) -> object:
        if value is None:
            return value
        v = str(value).strip().lower()
        if v not in ('active', 'inactive'):
            return value
        return v

    @field_validator("target_type", mode="before")
    @classmethod
    def _validate_target_type(cls, value: object) -> object:
        if value is None:
            return None
        target_type = str(value).strip().lower()
        if target_type not in ("boy", "teacher"):
            raise ValueError("target_type must be 'boy' or 'teacher'.")
        return target_type


class TripResponse(ORMResponse):
    id: int
    name: str
    cost: int
    class_id: int | None = None
    class_ids: list[int] = Field(default_factory=list)
    target_type: str | None = None
    created_at: date
    status: str