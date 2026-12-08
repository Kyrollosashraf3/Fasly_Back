"visits schemas: slot."

from datetime import date as Date
from datetime import datetime, time
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import VisitReqStatus

class VisitSlotCreate(BaseModel):
    father_id: int
    date: Date
    time_from: time
    time_to: time

    @field_validator("time_from", "time_to")
    @classmethod
    def local_clock_only(cls, value: time) -> time:
        if value.utcoffset() is not None:
            raise ValueError("استخدم التوقيت المحلي بدون منطقة زمنية.")
        return value

    @model_validator(mode="after")
    def time_range_is_valid(self):
        if self.time_to <= self.time_from:
            raise ValueError("وقت نهاية النافذة يجب أن يكون بعد وقت بدايتها.")
        return self

class VisitSlotUpdate(BaseModel):
    date: Date | None = None
    time_from: time | None = None
    time_to: time | None = None

    @field_validator("time_from", "time_to")
    @classmethod
    def local_clock_only(cls, value: time | None) -> time | None:
        if value is not None and value.utcoffset() is not None:
            raise ValueError("استخدم التوقيت المحلي بدون منطقة زمنية.")
        return value

    @model_validator(mode="after")
    def time_range_is_valid_when_complete(self):
        if (
            self.time_from is not None
            and self.time_to is not None
            and self.time_to <= self.time_from
        ):
            raise ValueError("وقت نهاية النافذة يجب أن يكون بعد وقت بدايتها.")
        return self

class VisitSlotOut(BaseModel):
    id: int
    father_id: int
    father_name: str
    date: Date
    time_from: time
    time_to: time

class AvailableVisitSlot(BaseModel):
    time_from: time
    time_to: time
