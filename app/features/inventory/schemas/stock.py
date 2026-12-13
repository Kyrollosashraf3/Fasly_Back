"inventory schemas: stock."

from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.models.enums import InvMovementType, InvRequestStatus

class InventoryStockLine(BaseModel):
    item_id: int
    qty: int = Field(ge=1)

class InventoryStockIn(BaseModel):
    note: str | None = None
    #: المكان اللي اتحطت فيه البضاعة الجديدة (من جدول ``inv_locations``).
    location_id: int | None = None
    lines: list[InventoryStockLine] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_items(self):
        ids = [line.item_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("لا يمكن تكرار الصنف في الحركة.")
        return self

class InventoryAdjust(BaseModel):
    new_qty: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=4000)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("سبب التعديل مطلوب.")
        return value

class InventoryWriteOff(BaseModel):
    qty: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=4000)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("سبب الإتلاف مطلوب.")
        return value

class InventoryMovementOut(BaseModel):
    id: int
    item_id: int
    item_name: str
    type: InvMovementType
    qty: int
    person_name: str | None
    note: str | None
    location_id: int | None = None
    location_name: str | None = None
    created_by_name: str | None
    created_at: datetime
    issue_id: int | None
