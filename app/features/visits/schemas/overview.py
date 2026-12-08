"visits schemas: overview."

from datetime import date as Date
from datetime import datetime, time
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import VisitReqStatus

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
