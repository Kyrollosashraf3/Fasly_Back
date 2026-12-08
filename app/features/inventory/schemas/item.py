"inventory schemas: item."

from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.models.enums import InvMovementType, InvRequestStatus

class InventoryItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    category_id: int | None = None
    unit: str = Field("قطعة", min_length=1, max_length=80)
    is_returnable: bool = True
    low_stock_threshold: int | None = Field(None, ge=0)
    location: str | None = Field(None, max_length=1000)
    location_id: int | None = None
    description: str | None = None
    initial_qty: int = Field(0, ge=0)

    @field_validator("name", "unit")
    @classmethod
    def trim_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("اسم الصنف والوحدة مطلوبان.")
        return value

class InventoryItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=255)
    category_id: int | None = None
    unit: str | None = Field(None, min_length=1, max_length=80)
    is_returnable: bool | None = None
    low_stock_threshold: int | None = Field(None, ge=0)
    location: str | None = Field(None, max_length=1000)
    location_id: int | None = None
    description: str | None = None

    @model_validator(mode="after")
    def validate_nullable_fields(self):
        for field in ("name", "unit", "is_returnable"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"الحقل {field} لا يقبل قيمة فارغة.")
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("اسم الصنف مطلوب.")
        if self.unit is not None:
            self.unit = self.unit.strip()
            if not self.unit:
                raise ValueError("الوحدة مطلوبة.")
        return self

class InventoryItemOut(BaseModel):
    id: int
    name: str
    category_id: int | None
    category_name: str | None
    unit: str
    is_returnable: bool
    low_stock_threshold: int | None
    location: str | None
    location_id: int | None = None
    location_name: str | None = None
    description: str | None
    qty_on_hand: int
    reserved: int
    available: int
    is_low: bool
    is_active: bool
