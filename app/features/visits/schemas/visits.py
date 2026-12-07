"""عقود موديول الاعتراف: مواعيد، طلبات، وسجلات."""

from datetime import date as DateType, datetime, time as TimeType

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import VisitReqStatus


# ================================================================== fathers


class VisitFatherOut(BaseModel):
    """أبونا زي ما قائمة الاختيار بتحتاجه: ``id`` = ``user_assigns.id``."""

    id: int
    father_name: str | None = None
    church_id: int | None = None


# ==================================================================== slots


class VisitSlotCreate(BaseModel):
    father_id: int = Field(..., description="معرف تعيين أبونا")
    date: DateType
    time_from: TimeType
    time_to: TimeType

    @model_validator(mode="after")
    def _check_range(self):
        if self.time_to <= self.time_from:
            raise ValueError("وقت النهاية لازم يكون بعد وقت البداية.")
        return self


class VisitSlotUpdate(BaseModel):
    date: DateType | None = None
    time_from: TimeType | None = None
    time_to: TimeType | None = None


class VisitSlotOut(BaseModel):
    id: int
    father_id: int
    father_name: str | None = None
    date: DateType
    time_from: TimeType
    time_to: TimeType


class AvailableSlotOut(BaseModel):
    time_from: TimeType
    time_to: TimeType
    minutes: int = Field(..., description="طول الجزء المتاح بالدقايق")


# ============================================================== visit requests


class VisitReqCreate(BaseModel):
    father_id: int
    person_id: int
    visit_date: DateType
    visit_time: TimeType
    minutes: int = Field(..., ge=5, le=30)


class VisitReqApprove(BaseModel):
    """تعديل اختياري قبل الموافقة؛ القيم القديمة بتتحفظ في ``orig_*``."""

    visit_date: DateType | None = None
    visit_time: TimeType | None = None
    minutes: int | None = Field(None, ge=5, le=30)


class VisitReqReject(BaseModel):
    reason: str | None = Field(None, max_length=2000)


class VisitReqOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    father_id: int
    father_name: str | None = None
    person_id: int
    person_name: str | None = None
    requested_by: int
    requested_by_name: str | None = None
    visit_date: DateType
    visit_time: TimeType
    minutes: int
    status: VisitReqStatus
    orig_visit_date: DateType | None = None
    orig_visit_time: TimeType | None = None
    reject_reason: str | None = None
    requested_at: datetime | None = None
    responded_at: datetime | None = None
    responded_by_name: str | None = None


# =================================================================== visits


class VisitCreate(BaseModel):
    person_id: int
    visit_date: DateType
    note: str | None = None
    next_visit_date: DateType | None = None
    request_id: int | None = None

    @model_validator(mode="after")
    def _check_next(self):
        if self.next_visit_date is not None and self.next_visit_date < self.visit_date:
            raise ValueError("ميعاد الزيارة الجاي لازم يكون بعد زيارة النهاردة.")
        return self


class VisitUpdate(BaseModel):
    visit_date: DateType | None = None
    note: str | None = None
    next_visit_date: DateType | None = None


class VisitOut(BaseModel):
    """بدون ``note`` خالص - أي حد غير الأب اللي كتب السجل."""

    id: int
    father_id: int
    father_name: str | None = None
    person_id: int
    person_name: str | None = None
    visit_date: DateType
    next_visit_date: DateType | None = None
    request_id: int | None = None


class VisitOutWithNote(VisitOut):
    """للأب اللي كتب السجل بس."""

    note: str | None = None


class OverviewItemOut(BaseModel):
    person_id: int
    name: str
    class_id: int | None = None
    last_visit_date: DateType | None = None
    last_father_name: str | None = None
    next_visit_date: DateType | None = None
    days_since_last: int | None = None
    status: str = Field(..., description="never / overdue / regular")
    has_upcoming_request: bool = False
