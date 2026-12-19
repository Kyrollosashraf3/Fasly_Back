from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.features.user.schemas.user import normalise_phone
from app.models.enums import FatherEnum, GenderEnum
from app.schemas.base import ORMResponse


class PersonCreate(BaseModel):
    """A shared person row for a boy or a servant."""

    full_name: str = Field(..., min_length=1, max_length=255)
    church_id: int | None = Field(
        None, description="Tenant of the row; only the platform owner may choose it"
    )
    gender: GenderEnum | None = None
    birth_date: date | None = None
    phone: str | None = Field(None, max_length=50)
    phone_2: str | None = Field(None, max_length=50)
    zone: str | None = Field(None, max_length=255)
    address: str | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    father_name: FatherEnum | None = None
    national_id: str | None = Field(None, max_length=20)
    skills: list[str] | None = None
    note: str | None = None
    issue_flag: bool | None = None

    @field_validator("full_name", mode="before")
    @classmethod
    def _trim_name(cls, value: object) -> object:
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("phone", "phone_2", mode="before")
    @classmethod
    def _normalise_phone(cls, value: object) -> object:
        return normalise_phone(value)

    @field_validator("national_id", mode="before")
    @classmethod
    def _trim_national_id(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("skills", mode="before")
    @classmethod
    def _coerce_skills(cls, value: object) -> object:
        if value is None or isinstance(value, list):
            return value
        if isinstance(value, str) and not value.strip():
            return None
        return [value]


class PersonUpdate(BaseModel):
    """Partial update - every field is optional."""

    full_name: str | None = Field(None, min_length=1, max_length=255)
    gender: GenderEnum | None = None
    birth_date: date | None = None
    phone: str | None = Field(None, max_length=50)
    phone_2: str | None = Field(None, max_length=50)
    zone: str | None = Field(None, max_length=255)
    address: str | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    father_name: FatherEnum | None = None
    national_id: str | None = Field(None, max_length=20)
    skills: list[str] | None = None
    note: str | None = None
    issue_flag: bool | None = None

    @field_validator("full_name", mode="before")
    @classmethod
    def _trim_name(cls, value: object) -> object:
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("phone", "phone_2", mode="before")
    @classmethod
    def _normalise_phone(cls, value: object) -> object:
        return normalise_phone(value)

    @field_validator("national_id", mode="before")
    @classmethod
    def _trim_national_id(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("skills", mode="before")
    @classmethod
    def _coerce_skills(cls, value: object) -> object:
        if value is None or isinstance(value, list):
            return value
        if isinstance(value, str) and not value.strip():
            return None
        return [value]


class PersonResponse(ORMResponse):
    """The public row, including the tenant it belongs to."""

    id: int
    church_id: int
    full_name: str
    gender: GenderEnum | None = None
    birth_date: date | None = None
    phone: str | None = None
    phone_2: str | None = None
    zone: str | None = None
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    father_name: FatherEnum | None = None
    national_id: str | None = None
    skills: list[str] | None = None
    note: str | None = None
    issue_flag: bool | None = None
    last_visit_date: date | None = None
    latest_image_id: UUID | None = None
    latest_image_url: str | None = None
    latest_image_note: str | None = None
    created_at: datetime
    updated_at: datetime | None = None


class PersonDirectoryEntry(BaseModel):
    """A person with the active roles/classes a picker needs."""

    id: int
    church_id: int
    full_name: str
    phone: str | None = None
    gender: GenderEnum | None = None
    roles: list[str] = []
    class_ids: list[int] = []
    latest_image_id: UUID | None = None
    latest_image_url: str | None = None
    latest_image_note: str | None = None
