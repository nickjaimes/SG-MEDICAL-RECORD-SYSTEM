from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class Sample(BaseModel):
    sample_uuid:    Optional[str] = None
    code:           str
    value:          float
    unit:           str = ""
    effective_time: datetime
    quality:        str = "verified"


class VitalsBatch(BaseModel):
    samples: list[Sample] = Field(min_length=1, max_length=500)


class LoginRequest(BaseModel):
    username: str
    password: str


class RuleUpdate(BaseModel):
    threshold:     Optional[float] = None
    dwell_seconds: Optional[int] = None
    severity:      Optional[str] = None
    message:       Optional[str] = None
    enabled:       Optional[bool] = None
