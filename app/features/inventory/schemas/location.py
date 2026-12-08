"""inventory schemas: location (أماكن التخزين)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class InventoryLocationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    note: str | None = Field(None, max_length=1000)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("اسم المكان مطلوب.")
        return value


class InventoryLocationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=255)
    note: str | None = Field(None, max_length=1000)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_name(self):
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("اسم المكان مطلوب.")
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("اسم المكان مطلوب.")
        return self


class InventoryLocationOut(BaseModel):
    id: int
    name: str
    note: str | None
    is_active: bool
    created_at: datetime | None = None
    items_count: int = 0
