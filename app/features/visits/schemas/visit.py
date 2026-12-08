from datetime import date as Date
from datetime import datetime, time

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.enums import VisitReqStatus


class VisitFatherOut(BaseModel):
    father_id: int
    father_name: str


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


class VisitCreate(BaseModel):
    person_id: int
    visit_date: Date
    note: str | None = None
    next_visit_date: Date | None = None
    request_id: int | None = None

    @model_validator(mode="after")
    def next_date_not_before_visit(self):
        if self.next_visit_date is not None and self.next_visit_date < self.visit_date:
            raise ValueError("ميعاد الاعتراف القادم لا يمكن أن يسبق تاريخ الاعتراف.")
        return self


class VisitUpdate(BaseModel):
    visit_date: Date | None = None
    note: str | None = None
    next_visit_date: Date | None = None


class VisitOut(BaseModel):
    id: int
    father_id: int
    father_name: str
    person_id: int
    person_name: str
    visit_date: Date
    next_visit_date: Date | None
    request_id: int | None


class VisitOutWithNote(VisitOut):
    note: str | None


class OverviewItemOut(BaseModel):
    person_id: int
    name: str
    class_id: int | None
    last_visit_date: Date | None
    last_father_name: str | None
    next_visit_date: Date | None
    days_since_last: int | None
    status: str
    has_upcoming_request: bool


VisitReqCreate = VisitRequestCreate
VisitReqUpdate = VisitRequestUpdate
VisitReqOut = VisitRequestOut

