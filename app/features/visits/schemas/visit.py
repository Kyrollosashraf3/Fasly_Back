"visits schemas: visit."

from datetime import date as Date
from datetime import datetime, time
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import VisitReqStatus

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
