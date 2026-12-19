from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user_id, require_role
from app.schemas.clinical import (
    AssessmentCreate,
    CarePlanCreate,
    ClinicalAmendmentCreate,
    ClinicalNoteCreate,
    ClinicalNoteUpdate,
    ConditionCreate,
    EncounterCreate,
    EpisodeCreate,
    MedicationRequestCreate,
    PatientCreate,
    PractitionerCreate,
)
from app.services.clinical_service import ClinicalService

router = APIRouter(prefix="/api/v1/clinical", tags=["Tier 3 Clinical EMR"])

CLINICIAN_ROLES = ["counsellor", "clinical_psychologist", "psychiatrist"]
CLINICIAN_OR_ADMIN_ROLES = [*CLINICIAN_ROLES, "platform_administrator"]
CLINICAL_READ_ROLES = ["member", *CLINICIAN_ROLES, "platform_administrator"]


@router.get("/patients")
async def list_patients(
    _role: str = Depends(require_role(CLINICIAN_OR_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_patients()


@router.post("/patients", status_code=201)
async def create_patient(
    payload: PatientCreate,
    _role: str = Depends(require_role(CLINICIAN_OR_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_patient(payload)


@router.get("/practitioners")
async def list_practitioners(
    specialty: Optional[str] = Query(default=None),
    licensing_state: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_practitioners(specialty=specialty, licensing_state=licensing_state)


@router.post("/practitioners", status_code=201)
async def create_practitioner(
    payload: PractitionerCreate,
    user_id: str = Depends(get_current_user_id),
    _role: str = Depends(require_role(CLINICIAN_OR_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_practitioner(user_id, payload)


@router.get("/episodes")
async def list_episodes(
    patient_id: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_episodes(patient_id=patient_id)


@router.post("/episodes", status_code=201)
async def create_episode(
    payload: EpisodeCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_episode(user_id, role, payload)


@router.get("/encounters")
async def list_encounters(
    patient_id: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_encounters(patient_id=patient_id)


@router.post("/encounters", status_code=201)
async def create_encounter(
    payload: EncounterCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_encounter(user_id, role, payload)


@router.get("/conditions")
async def list_conditions(
    patient_id: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_conditions(patient_id=patient_id)


@router.post("/conditions", status_code=201)
async def create_condition(
    payload: ConditionCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_condition(user_id, role, payload)


@router.get("/assessments")
async def list_assessments(
    patient_id: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_assessments(patient_id=patient_id)


@router.post("/assessments", status_code=201)
async def create_assessment(
    payload: AssessmentCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_assessment(user_id, role, payload)


@router.get("/notes")
async def list_notes(
    patient_id: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_notes(patient_id=patient_id)


@router.post("/notes", status_code=201)
async def create_note(
    payload: ClinicalNoteCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_note(user_id, role, payload)


@router.patch("/notes/{note_id}")
async def update_note(
    note_id: str,
    payload: ClinicalNoteUpdate,
    _role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).update_note(note_id, payload)


@router.delete("/notes/{note_id}")
async def delete_note(
    note_id: str,
    _role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).delete_note(note_id)


@router.post("/notes/{note_id}/submit-review")
async def submit_note_for_review(
    note_id: str,
    _role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).submit_note_for_review(note_id)


@router.post("/notes/{note_id}/sign")
async def sign_note(
    note_id: str,
    user_id: str = Depends(get_current_user_id),
    _role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).sign_note(note_id, user_id)


@router.post("/notes/{note_id}/amend")
async def amend_note(
    note_id: str,
    payload: ClinicalAmendmentCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).amend_note(note_id, user_id, role, payload)


@router.get("/care-plans")
async def list_care_plans(
    patient_id: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_care_plans(patient_id=patient_id)


@router.post("/care-plans", status_code=201)
async def create_care_plan(
    payload: CarePlanCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(CLINICIAN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_care_plan(user_id, role, payload)


@router.get("/medication-requests")
async def list_medication_requests(
    patient_id: Optional[str] = Query(default=None),
    _role: str = Depends(require_role(CLINICAL_READ_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).list_medication_requests(patient_id=patient_id)


@router.post("/medication-requests", status_code=201)
async def create_medication_request(
    payload: MedicationRequestCreate,
    user_id: str = Depends(get_current_user_id),
    role: str = Depends(require_role(["psychiatrist"])),
    db: AsyncSession = Depends(get_db),
):
    return await ClinicalService(db).create_medication_request(user_id, role, payload)
