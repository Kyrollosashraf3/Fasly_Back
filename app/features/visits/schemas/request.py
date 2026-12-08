"visits schemas: request."

from datetime import date as Date
from datetime import datetime, time
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import GenderEnum, VisitReqStatus

class VisitPersonCreate(BaseModel):
    """شخص جديد أثناء الحجز: بياناته كاملة والفصل اختياري.

    لو ``class_id`` اتحدد بيتعمل له تعيين «ولد» في الفصل ده. لو الفصل مش
    متاح (أو مش اتحدد)، الشخص بيتحفظ في ``persons`` لوحده من غير
    ``user_assigns`` ويتعين بعدين من الشعب.
    """

    full_name: str = Field(..., min_length=1, max_length=255)
    gender: GenderEnum | None = None
    birth_date: Date | None = None
    phone: str | None = Field(None, max_length=50)
    phone_2: str | None = Field(None, max_length=50)
    zone: str | None = Field(None, max_length=255)
    address: str | None = None
    national_id: str | None = Field(None, max_length=20)
    note: str | None = None
    #: الفصل اللي بيتعين فيه كولد — لو متاح.
    class_id: int | None = None

    @field_validator("full_name", mode="before")
    @classmethod
    def _trim_name(cls, value: object) -> object:
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("phone", "phone_2", mode="before")
    @classmethod
    def _normalise_phone(cls, value: object) -> object:
        # local import: common imports these schemas, so a module-level import
        # would be circular.
        from app.core.data.common import normalise_phone

        return normalise_phone(value)

class VisitRequestCreate(BaseModel):
    father_id: int
    #: شخص موجود في ``persons`` أو ``new_person`` لشخص جديد — واحد بس الاتنين.
    person_id: int | None = None
    new_person: VisitPersonCreate | None = None
    visit_date: Date
    visit_time: time
    minutes: int = Field(ge=5, le=30)

    @model_validator(mode="after")
    def _one_person(self) -> "VisitRequestCreate":
        if (self.person_id is None) == (self.new_person is None):
            raise ValueError("اختار شخص موجود أو ضيف شخص جديد — واحد بس من الاتنين.")
        return self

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
