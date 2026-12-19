from datetime import date, datetime

from pydantic import BaseModel, field_validator

from app.schemas.base import ORMResponse


class UserAssignmentCreate(BaseModel):
    person_id: int
    role_id: int
    class_id: int | None = None
    church_id: int | None = None
    service_year_id: int | None = None
    is_active: bool | None = None


class UserAssignmentUpdate(BaseModel):
    person_id: int | None = None
    role_id: int | None = None
    class_id: int | None = None
    is_active: bool | None = None
    end_reason: str | None = None

    @field_validator("person_id", "role_id", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("cannot be null")
        return value


class UserAssignmentResponse(ORMResponse):
    id: int
    church_id: int
    person_id: int
    role_id: int
    class_id: int | None = None
    service_year_id: int | None = None
    ended_at: date | None = None
    end_reason: str | None = None
    is_active: bool | None = None
    created_at: datetime
