"visits schemas: father."

from datetime import date as Date
from datetime import datetime, time
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import VisitReqStatus

class VisitFatherOut(BaseModel):
    father_id: int
    father_name: str
