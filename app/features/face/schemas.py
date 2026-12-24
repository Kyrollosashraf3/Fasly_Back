from datetime import datetime

from pydantic import BaseModel


class FaceStatusOut(BaseModel):
    """One boy of the class and whether his face is registered."""

    assignment_id: int
    person_id: int
    full_name: str
    has_face: bool
    updated_at: datetime | None = None


class FaceRegisterFromPhotosOut(BaseModel):
    """Summary of registering class faces from the boys' uploaded photos."""

    total: int
    registered: int
    no_photo: int
    failed: int
    rows: list[FaceStatusOut] = []


class FaceMatchOut(BaseModel):
    """Result of matching one captured face against the class."""

    matched: bool
    assignment_id: int | None = None
    person_id: int | None = None
    full_name: str = ""
    score: float | None = None
    threshold: float
