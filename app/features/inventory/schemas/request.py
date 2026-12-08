"""inventory schemas: request."""

from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.models.enums import InvMovementType, InvRequestStatus

class InventoryRequestLineCreate(BaseModel):
    item_id: int
    qty: int = Field(ge=1)
    note: str | None = None

class InventoryRequestCustomLine(BaseModel):
    """سطر لصنف مش موجود في المخزن: الطالب بيكتب الاسم والوحدة بنفسه."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    unit: str = Field("قطعة", min_length=1, max_length=80)
    category_id: int | None = None
    qty: int = Field(ge=1)
    note: str | None = None

    @field_validator("name", "unit")
    @classmethod
    def trim_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("اسم الصنف والوحدة مطلوبان.")
        return value

class InventoryRequestCreate(BaseModel):
    class_id: int | None = None
    needed_date: date | None = None
    purpose: str | None = None
    lines: list[InventoryRequestLineCreate] = Field(default_factory=list)
    custom_lines: list[InventoryRequestCustomLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_lines(self):
        ids = [line.item_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("لا يمكن تكرار الصنف في الطلب.")
        names = [line.name.casefold() for line in self.custom_lines]
        if len(names) != len(set(names)):
            raise ValueError("لا يمكن تكرار الصنف في الطلب.")
        if not self.lines and not self.custom_lines:
            raise ValueError("الطلب لازم يحتوي على صنف واحد على الأقل.")
        return self

class InventoryRequestApproveLine(BaseModel):
    line_id: int
    qty_approved: int = Field(ge=0)

class InventoryRequestApprove(BaseModel):
    lines: list[InventoryRequestApproveLine] | None = None

    @model_validator(mode="after")
    def unique_lines(self):
        if self.lines is not None:
            ids = [line.line_id for line in self.lines]
            if len(ids) != len(set(ids)):
                raise ValueError("لا يمكن تكرار سطر الطلب.")
        return self

class InventoryRequestReject(BaseModel):
    reason: str | None = Field(None, max_length=4000)

class InventoryRequestLineOut(BaseModel):
    id: int
    item_id: int | None
    item_name: str
    unit: str
    qty_requested: int
    qty_approved: int | None
    qty_issued: int
    note: str | None
    #: صنف مش موجود في المخزن وقت الطلب (الطالب هو اللي كتب اسمه).
    is_new_item: bool = False
    requested_category_id: int | None = None
    requested_category_name: str | None = None

class InventoryRequestOut(BaseModel):
    id: int
    requested_by: int
    requested_by_name: str | None
    class_id: int | None
    class_name: str | None
    needed_date: date | None
    purpose: str | None
    status: InvRequestStatus
    reject_reason: str | None
    requested_at: datetime
    decided_at: datetime | None
    decided_by_name: str | None
    lines: list[InventoryRequestLineOut]
