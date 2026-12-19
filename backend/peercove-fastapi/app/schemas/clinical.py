from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class PatientCreate(BaseModel):
    member_id: str
    full_name: str
    date_of_birth: Optional[str] = None
    gender: Optional[str] = None
    jurisdiction_state: Optional[str] = None
    emergency_contact: Dict[str, Any] = Field(default_factory=dict)
    clinical_consent_granted: bool = False


class PractitionerCreate(BaseModel):
    user_id: Optional[str] = None
    display_name: str
    role_code: Literal["counsellor", "clinical_psychologist", "psychiatrist"]
    specialty: str
    license_number: str
    licensing_state: str
    is_verified: bool = True
    accepting_patients: bool = True


class EpisodeCreate(BaseModel):
    patient_id: str
    primary_practitioner_id: Optional[str] = None
    title: str
    status: Literal["active", "finished", "cancelled"] = "active"


class EncounterCreate(BaseModel):
    episode_id: str
    patient_id: str
    practitioner_id: Optional[str] = None
    encounter_type: str = "teletherapy_video"
    status: Literal["planned", "in-progress", "finished", "cancelled"] = "planned"
    livekit_room_name: Optional[str] = None
    duration_minutes: int = 45


class ConditionCreate(BaseModel):
    patient_id: str
    episode_id: Optional[str] = None
    coding_system: Literal["DSM-5", "ICD-11"] = "ICD-11"
    code: str
    display_name: str
    clinical_status: Literal["active", "remission", "resolved"] = "active"


class AssessmentCreate(BaseModel):
    patient_id: str
    encounter_id: Optional[str] = None
    instrument: Literal["PHQ-9", "GAD-7", "PCL-5", "AUDIT-C"]
    total_score: int = Field(..., ge=0, le=80)
    severity_band: Optional[str] = None
    responses: Dict[str, Any] = Field(default_factory=dict)


class ClinicalNoteCreate(BaseModel):
    patient_id: str
    episode_id: Optional[str] = None
    encounter_id: str
    note_format: Literal["SOAP", "DAP", "BIRP"] = "SOAP"
    content: str = Field(..., min_length=1)


class ClinicalNoteUpdate(BaseModel):
    note_format: Optional[Literal["SOAP", "DAP", "BIRP"]] = None
    content: Optional[str] = Field(default=None, min_length=1)


class ClinicalAmendmentCreate(BaseModel):
    reason: str = Field(..., min_length=3)
    addendum: str = Field(..., min_length=1)


class CarePlanCreate(BaseModel):
    patient_id: str
    episode_id: Optional[str] = None
    title: str
    status: Literal["draft", "active", "completed", "revoked"] = "active"
    goals: List[str] = Field(default_factory=list)
    interventions: List[str] = Field(default_factory=list)
    review_date: Optional[str] = None


class MedicationRequestCreate(BaseModel):
    patient_id: str
    episode_id: Optional[str] = None
    encounter_id: Optional[str] = None
    medication_name: str
    dosage_instruction: str
    quantity: Optional[str] = None
    refills: int = Field(default=0, ge=0)
