"""Image API contracts."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    church_id: int
    user_id: int | None = None
    uploader_name: str | None = None
    person_id: int | None = None
    lesson_assign_id: int | None = None
    reference_folder_id: int | None = None
    note: str | None = None
    file_name: str
    content_type: str
    file_size: int
    storage_key: str
    image_url: str
    created_at: datetime | None = None


class ImageUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = None
