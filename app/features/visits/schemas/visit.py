"visits schemas: visit."

from datetime import date as Date
from datetime import datetime, time
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import VisitReqStatus
from app.features.visits.schemas.request import VisitPersonCreate

class VisitCreate(BaseModel):
    #: شخص موجود في ``persons`` أو ``new_person`` لشخص مش مسجل — واحد بس.
    person_id: int | None = None
    new_person: VisitPersonCreate | None = None
    visit_date: Date
    note: str | None = None
    next_visit_date: Date | None = None
    #: الكاهن يقدر يحدد وقت ومدة الاعتراف الجاي — الطلب بيتقبل تلقائيًا.
    next_visit_time: time | None = None
    next_visit_minutes: int | None = Field(None, ge=5, le=180)
    request_id: int | None = None

    @model_validator(mode="after")
    def _next_time_needs_date(self):
        if self.next_visit_time is not None and self.next_visit_date is None:
            raise ValueError("حدد تاريخ الاعتراف الجاي قبل وقته.")
        return self

    @model_validator(mode="after")
    def _one_person(self):
        if (self.person_id is None) == (self.new_person is None):
            raise ValueError("اختار الشخص أو ضيف شخص جديد — واحد بس من الاتنين.")
        return self

    @model_validator(mode="after")
    def next_date_not_before_visit(self):
        if self.next_visit_date is not None and self.next_visit_date < self.visit_date:
            raise ValueError("ميعاد الاعتراف القادم لا يمكن أن يسبق تاريخ الاعتراف.")
        return self

class VisitUpdate(BaseModel):
    visit_date: Date | None = None
    note: str | None = None
    next_visit_date: Date | None = None
    next_visit_time: time | None = None
    next_visit_minutes: int | None = Field(None, ge=5, le=180)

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
