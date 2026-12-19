"""Reference folder API contracts."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FolderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    parent_id: int | None = None
    class_ids: list[int] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _trim_name(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("اسم الفولدر مطلوب.")
        return value

    @field_validator("class_ids")
    @classmethod
    def _unique_classes(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(int(item) for item in value))


class FolderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=255)
    class_ids: list[int] | None = None

    @field_validator("name")
    @classmethod
    def _trim_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("اسم الفولدر مطلوب.")
        return value

    @field_validator("class_ids")
    @classmethod
    def _unique_classes(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        return list(dict.fromkeys(int(item) for item in value))


class ReferenceFolderOut(BaseModel):
    id: int
    church_id: int
    parent_id: int | None = None
    name: str
    class_ids: list[int] = Field(default_factory=list)
    class_names: list[str] = Field(default_factory=list)
    effective_class_ids: list[int] = Field(default_factory=list)
    effective_class_names: list[str] = Field(default_factory=list)
    file_count: int = 0
    created_by: int | None = None
    created_by_name: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
