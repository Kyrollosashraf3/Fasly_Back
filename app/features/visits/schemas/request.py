"visits schemas: request."

from datetime import date as Date
from datetime import datetime, time
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import VisitReqStatus

class VisitRequestCreate(BaseModel):
    father_id: int
    person_id: int
    visit_date: Date
    visit_time: time
    minutes: int = Field(ge=5, le=30)

    @field_validator("visit_time")
    @classmethod
    def local_clock_only(cls, value: time) -> time:
        if value.utcoffset() is not None:
            raise ValueError("استخدم التوقيت المحلي بدون منطقة زمنية.")
        return value

class VisitRequestUpdate(BaseModel):
    visit_date: Date | None = None
    visit_time: time | None = None
    minutes: int | None = Field(None, ge=5, le=30)

    @field_validator("visit_time")
    @classmethod
    def local_clock_only(cls, value: time | None) -> time | None:
        if value is not None and value.utcoffset() is not None:
            raise ValueError("استخدم التوقيت المحلي بدون منطقة زمنية.")
        return value

class VisitRequestApprove(VisitRequestUpdate):
    pass

class VisitRequestReject(BaseModel):
    reason: str | None = Field(None, max_length=4000)

class VisitRequestOut(BaseModel):
    id: int
    father_id: int
    father_name: str
    person_id: int
    person_name: str
    requested_by: int
    requested_by_name: str | None
    visit_date: Date
    visit_time: time
    minutes: int
    status: VisitReqStatus
    orig_visit_date: Date | None
    orig_visit_time: time | None
    reject_reason: str | None
    requested_at: datetime
    responded_at: datetime | None
    responded_by_name: str | None
