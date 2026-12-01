from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from datetime import datetime

class IntakeCreate(BaseModel):
    channel: str = "text"
    locale: str = "en"
    consentId: Optional[str] = None


class IntakeUpdate(BaseModel):
    status: str = "completed"


class IntakeResponseCreate(BaseModel):
    # Support both legacy ({question_id, response}) and completePeerCoveIntakeAction payloads
    question_id: Optional[str] = None
    response: Optional[str] = None
    sequenceNo: Optional[int] = None
    responseState: Optional[str] = "answered"
    sourceType: Optional[str] = "member"
    content: Optional[str] = None

class IntakeSessionResponse(BaseModel):
    id: str
    member_id: str
    channel: str
    status: str
    locale: str
    started_at: datetime
    completed_at: Optional[datetime] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

