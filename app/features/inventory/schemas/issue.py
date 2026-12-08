"inventory schemas: issue."

from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.models.enums import InvMovementType, InvRequestStatus

class InventoryIssueLineCreate(BaseModel):
    item_id: int
    qty: int = Field(ge=1)
    is_returnable: bool | None = None
    request_line_id: int | None = None

class InventoryIssueCreate(BaseModel):
    issued_to_person_id: int
    request_id: int | None = None
    expected_return_date: date | None = None
    note: str | None = None
    lines: list[InventoryIssueLineCreate] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_items(self):
        ids = [line.item_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("لا يمكن تكرار الصنف في التسليم.")
        return self

class InventoryReturnLine(BaseModel):
    issue_line_id: int
    qty_returned: int = Field(0, ge=0)
    qty_lost: int = Field(0, ge=0)
    note: str | None = None

    @model_validator(mode="after")
    def positive_quantity(self):
        if self.qty_returned + self.qty_lost <= 0:
            raise ValueError("حدد كمية مرجعة أو مفقودة.")
        return self

class InventoryIssueReturn(BaseModel):
    returned_by_person_id: int | None = None
    lines: list[InventoryReturnLine] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_lines(self):
        ids = [line.issue_line_id for line in self.lines]
        if len(ids) != len(set(ids)):
            raise ValueError("لا يمكن تكرار سطر التسليم.")
        return self

class InventoryIssueVoid(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("سبب إلغاء التسليم مطلوب.")
        return value

class InventoryIssueLineOut(BaseModel):
    id: int
    item_id: int
    item_name: str
    unit: str
    qty: int
    is_returnable: bool
    qty_returned: int
    qty_lost: int
    remaining: int

class InventoryIssueOut(BaseModel):
    id: int
    issued_to_person_id: int
    person_name: str
    issued_by_name: str | None
    issued_at: datetime
    request_id: int | None
    expected_return_date: date | None
    note: str | None
    voided_at: datetime | None
    voided_by_name: str | None
    void_reason: str | None
    lines: list[InventoryIssueLineOut]
