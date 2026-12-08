"inventory schemas: report."

from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.models.enums import InvMovementType, InvRequestStatus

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
