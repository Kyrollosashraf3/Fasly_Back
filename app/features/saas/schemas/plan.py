from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.features.saas.catalog import clean_features
from app.schemas.base import ORMResponse

BillingPeriod = Literal["monthly", "yearly"]


class PlanCreate(BaseModel):
    """A new package: its features, its person cap, its price and its period."""

    name: str = Field(..., min_length=1, max_length=120)
    code: str | None = Field(None, max_length=60)
    billing_period: BillingPeriod = "monthly"
    price: float = Field(0, ge=0)
    max_persons: int | None = Field(None, ge=0)
    features: list[str] = Field(default_factory=list)
    description: str | None = None
    is_active: bool = True

    _clean = field_validator("features")(lambda value: clean_features(value))


class PlanUpdate(BaseModel):
    """Partial update - only the fields sent are applied."""

    name: str | None = Field(None, min_length=1, max_length=120)
    code: str | None = Field(None, max_length=60)
    billing_period: BillingPeriod | None = None
    price: float | None = Field(None, ge=0)
    max_persons: int | None = Field(None, ge=0)
    features: list[str] | None = None
    description: str | None = None
    is_active: bool | None = None

    _clean = field_validator("features")(
        lambda value: clean_features(value) if value is not None else None
    )


class PlanResponse(ORMResponse):
    id: int
    name: str
    code: str
    billing_period: str
    price: float
    max_persons: int | None = None
    features: list[str] = Field(default_factory=list)
    description: str | None = None
    is_active: bool
    period_label: str = ""
    duration_months: int = 1
    created_at: datetime | None = None


class SubscriptionResponse(BaseModel):
    """What one church's subscription looks like right now."""

    church_id: int
    church_name: str
    status: str
    is_active: bool
    expiry_date: date | None = None
    started_on: date | None = None
    days_left: int | None = None
    plan: PlanResponse | None = None
    persons_count: int = 0
    persons_remaining: int | None = None
    features: list[dict] = Field(default_factory=list)
    note: str | None = None


class ActivatePlanRequest(BaseModel):
    """Pin a package to a church and, unless given, derive the expiry date."""

    plan_id: int
    started_on: date | None = Field(
        None, description="Activation date; today when empty"
    )
    expiry_date: date | None = Field(
        None, description="Manual expiry; computed from the plan when empty"
    )
