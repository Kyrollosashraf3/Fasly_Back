"inventory schemas: request."

from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.models.enums import InvMovementType, InvRequestStatus

class InventoryRequestLineCreate(BaseModel):
    item_id: int
    qty: int = Field(ge=1)
    note: str | None = None

class InventoryRequestCreate(BaseModel):
    class_id: int | None = None
    needed_date: date | None = None
    purpose: str | None = None
    lines: list[InventoryRequestLineCreate] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_items(self):
        ids = [line.item_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("لا يمكن تكرار الصنف في الطلب.")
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
    item_id: int
    item_name: str
    unit: str
    qty_requested: int
    qty_approved: int | None
    qty_issued: int
    note: str | None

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
