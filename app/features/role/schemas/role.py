from pydantic import BaseModel, Field, field_validator

from app.schemas.base import ORMResponse


class RoleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)
    description: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _normalise_name(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class RoleUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=50)
    description: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _normalise_name(cls, value: object) -> object:
        if value is None:
            raise ValueError("name cannot be null")
        if isinstance(value, str) and not value.strip():
            raise ValueError("name cannot be empty")
        return value.strip().upper() if isinstance(value, str) else value


class RoleResponse(ORMResponse):
    id: int
    name: str
    description: str | None = None
