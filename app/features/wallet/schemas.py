"""سكيمات الطايو والمحفظة وحساب الولد."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.features.user.schemas.user import normalise_phone


class BudgetSet(BaseModel):
    class_id: int
    limit_amount: int = Field(ge=0)
    service_year_id: int | None = None


class BoyTokenSend(BaseModel):
    boy_assignment_id: int
    amount: int = Field(gt=0)
    note: str | None = None


class BoyTokenAdjust(BaseModel):
    boy_assignment_id: int
    direction: Literal["charge", "deduct"]
    amount: int = Field(gt=0)
    note: str | None = None


class TeamTokenSend(BaseModel):
    team_id: int
    amount: int = Field(gt=0)
    note: str | None = None


class TeamTokenAdjust(BaseModel):
    team_id: int
    direction: Literal["charge", "deduct"]
    amount: int = Field(gt=0)
    note: str | None = None


class WalletTransactionResponse(BaseModel):
    id: int
    amount: int
    kind: str
    note: str | None = None
    class_id: int | None = None
    ref_type: str | None = None
    ref_id: int | None = None
    created_at: datetime
    created_by: int | None = None
    created_by_name: str | None = None


class BoyWalletResponse(BaseModel):
    person_id: int
    boy_assignment_id: int
    boy_name: str
    balance: int
    transactions: list[WalletTransactionResponse] = []


class BudgetResponse(BaseModel):
    id: int | None = None
    class_id: int
    class_name: str | None = None
    service_year_id: int | None = None
    service_year_name: str | None = None
    limit_amount: int
    used: int
    remaining: int


class TeamStanding(BaseModel):
    team_id: int
    team_name: str
    class_id: int
    balance: int
    total_received: int
    total_deducted: int


class TeamTokenEntryResponse(BaseModel):
    id: int
    team_id: int
    amount: int
    kind: str
    note: str | None = None
    service_year_id: int
    created_at: datetime
    created_by: int | None = None
    created_by_name: str | None = None


class BoyProfileUpdate(BaseModel):
    """البيانات اللي الولد يقدر يعدلها بنفسه."""

    full_name: str | None = Field(None, min_length=1, max_length=255)
    phone: str | None = Field(None, max_length=50)
    phone_2: str | None = Field(None, max_length=50)
    birth_date: date | None = None
    zone: str | None = Field(None, max_length=255)
    address: str | None = None
    note: str | None = None
    skills: list[str] | None = None

    @field_validator("full_name", mode="before")
    @classmethod
    def _trim_name(cls, value: object) -> object:
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("phone", "phone_2", mode="before")
    @classmethod
    def _normalise_phone(cls, value: object) -> object:
        return normalise_phone(value)
