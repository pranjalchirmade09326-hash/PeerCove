"""
Tier 3 Clinical Mental Healthcare & EMR Domain Models (HL7 FHIR R4 aligned).

Entities:
- Patient (patients)
- Practitioner (practitioners)
- ClinicalEpisode (clinical_episodes -> FHIR EpisodeOfCare)
- ClinicalEncounter (clinical_encounters -> FHIR Encounter)
- ClinicalCondition (clinical_conditions -> FHIR Condition / DSM-5 / ICD-11)
- ClinicalAssessment (clinical_assessments -> FHIR QuestionnaireResponse)
- ClinicalNote (clinical_notes -> FHIR Composition / DocumentReference, AES-256-GCM encrypted)
- ClinicalAmendment (clinical_amendments -> immutable addendum records)
- CarePlan (care_plans -> FHIR CarePlan)
- MedicationRequest (medication_requests -> FHIR MedicationRequest, psychiatrist-only)
"""
from datetime import datetime, timezone
import uuid
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    LargeBinary,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Patient(Base):
    __tablename__ = "patients"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False, unique=True)
    full_name = Column(Text, nullable=False)
    date_of_birth = Column(Text, nullable=True)
    gender = Column(Text, nullable=True)
    jurisdiction_state = Column(Text, nullable=True)
    emergency_contact = Column(JSON, default=dict, nullable=False)
    clinical_consent_granted = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    episodes = relationship("ClinicalEpisode", back_populates="patient")


class Practitioner(Base):
    __tablename__ = "practitioners"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False, unique=True)
    display_name = Column(Text, nullable=False)
    role_code = Column(Text, nullable=False)  # counsellor | clinical_psychologist | psychiatrist
    specialty = Column(Text, nullable=False)
    license_number = Column(Text, nullable=False)
    licensing_state = Column(Text, nullable=False)
    is_verified = Column(Boolean, default=True, nullable=False)
    accepting_patients = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ClinicalEpisode(Base):
    __tablename__ = "clinical_episodes"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("clinical.patients.id"), nullable=False)
    primary_practitioner_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=False)
    title = Column(Text, nullable=False)
    status = Column(Text, default="active", nullable=False)  # active | finished | cancelled
    started_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    patient = relationship("Patient", back_populates="episodes")


class ClinicalEncounter(Base):
    __tablename__ = "clinical_encounters"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    episode_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_episodes.id"), nullable=False)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("clinical.patients.id"), nullable=False)
    practitioner_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=False)
    encounter_type = Column(Text, default="teletherapy_video", nullable=False)
    status = Column(Text, default="planned", nullable=False)  # planned | in-progress | finished | cancelled
    livekit_room_name = Column(Text, nullable=True)
    scheduled_at = Column(DateTime(timezone=True), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    duration_minutes = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ClinicalCondition(Base):
    __tablename__ = "clinical_conditions"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("clinical.patients.id"), nullable=False)
    episode_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_episodes.id"), nullable=True)
    diagnosed_by_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=False)
    coding_system = Column(Text, default="ICD-11", nullable=False)  # DSM-5 | ICD-11
    code = Column(Text, nullable=False)
    display_name = Column(Text, nullable=False)
    clinical_status = Column(Text, default="active", nullable=False)  # active | remission | resolved
    recorded_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ClinicalAssessment(Base):
    __tablename__ = "clinical_assessments"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("clinical.patients.id"), nullable=False)
    encounter_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_encounters.id"), nullable=True)
    practitioner_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=True)
    instrument = Column(Text, nullable=False)  # PHQ-9 | GAD-7 | PCL-5 | AUDIT-C
    total_score = Column(Integer, nullable=False)
    severity_band = Column(Text, nullable=False)
    responses = Column(JSON, default=dict, nullable=False)
    administered_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ClinicalNote(Base):
    __tablename__ = "clinical_notes"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("clinical.patients.id"), nullable=False)
    episode_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_episodes.id"), nullable=True)
    encounter_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_encounters.id"), nullable=False)
    author_practitioner_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=False)
    note_format = Column(Text, default="SOAP", nullable=False)  # SOAP | DAP | BIRP
    status = Column(Text, default="DRAFT", nullable=False)  # DRAFT | PENDING_REVIEW | SIGNED | AMENDED
    content_ciphertext = Column(LargeBinary, nullable=False)
    key_version = Column(Text, nullable=False)
    signed_at = Column(DateTime(timezone=True), nullable=True)
    signed_by_user_id = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    amendments = relationship("ClinicalAmendment", back_populates="note")


class ClinicalAmendment(Base):
    __tablename__ = "clinical_amendments"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    clinical_note_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_notes.id"), nullable=False)
    author_practitioner_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=False)
    author_user_id = Column(Text, nullable=False)
    reason = Column(Text, nullable=False)
    addendum_ciphertext = Column(LargeBinary, nullable=False)
    key_version = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    note = relationship("ClinicalNote", back_populates="amendments")


class CarePlan(Base):
    __tablename__ = "care_plans"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("clinical.patients.id"), nullable=False)
    episode_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_episodes.id"), nullable=True)
    author_practitioner_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=False)
    title = Column(Text, nullable=False)
    status = Column(Text, default="active", nullable=False)  # draft | active | completed | revoked
    goals = Column(JSON, default=list, nullable=False)
    interventions = Column(JSON, default=list, nullable=False)
    review_date = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class MedicationRequest(Base):
    __tablename__ = "medication_requests"
    __table_args__ = {"schema": "clinical"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("clinical.patients.id"), nullable=False)
    episode_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_episodes.id"), nullable=True)
    encounter_id = Column(UUID(as_uuid=True), ForeignKey("clinical.clinical_encounters.id"), nullable=True)
    prescriber_practitioner_id = Column(UUID(as_uuid=True), ForeignKey("clinical.practitioners.id"), nullable=False)
    medication_name = Column(Text, nullable=False)
    dosage_instruction = Column(Text, nullable=False)
    quantity = Column(Text, nullable=True)
    refills = Column(Integer, default=0, nullable=False)
    status = Column(Text, default="active", nullable=False)  # active | completed | stopped | cancelled
    authored_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
