from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import InvMovementType, InvRequestStatus


class InventoryCategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("اسم التصنيف مطلوب.")
        return value


class InventoryCategoryUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("اسم التصنيف مطلوب.")
        return value.strip() if value is not None else None


class InventoryCategoryOut(BaseModel):
    id: int
    name: str
    created_at: datetime


class InventoryItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    category_id: int | None = None
    unit: str = Field("قطعة", min_length=1, max_length=80)
    is_returnable: bool = True
    low_stock_threshold: int | None = Field(None, ge=0)
    location: str | None = Field(None, max_length=1000)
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
    description: str | None
    qty_on_hand: int
    reserved: int
    available: int
    is_low: bool
    is_active: bool


class InventoryStockLine(BaseModel):
    item_id: int
    qty: int = Field(ge=1)


class InventoryStockIn(BaseModel):
    note: str | None = None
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
            raise ValueError("سبب الجرد مطلوب.")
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
    created_by_name: str | None
    created_at: datetime
    issue_id: int | None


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


class InventoryOutstandingOut(BaseModel):
    issue_id: int
    issued_at: datetime
    person_id: int
    person_name: str
    item_id: int
    item_name: str
    unit: str
    qty: int
    qty_returned: int
    qty_lost: int
    remaining: int
    expected_return_date: date | None
    is_overdue: bool
    days_out: int


class InventorySummary(BaseModel):
    items_count: int
    low_stock_count: int
    pending_requests: int
    approved_waiting_issue: int
    outstanding_lines: int
    overdue_lines: int
