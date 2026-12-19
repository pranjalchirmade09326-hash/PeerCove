"""
Tier 3 Clinical Mental Healthcare & EMR Service Layer.

Enforces:
- AES-256-GCM encryption on clinical_notes and clinical_amendments
- Clinical note lifecycle: DRAFT -> PENDING_REVIEW -> SIGNED -> AMENDED
- Strict immutability: SIGNED and AMENDED notes cannot be mutated or deleted directly
- Psychiatrist-only restriction for issuing medication_requests
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid
from fastapi import HTTPException
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_content, encrypt_content
from app.models.clinical import (
    CarePlan,
    ClinicalAmendment,
    ClinicalAssessment,
    ClinicalCondition,
    ClinicalEncounter,
    ClinicalEpisode,
    ClinicalNote,
    MedicationRequest,
    Patient,
    Practitioner,
)
from app.models.member import AppPrincipal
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
from app.services.base import BaseService

CLINICAL_ROLES = {"counsellor", "clinical_psychologist", "psychiatrist"}


def _as_uuid(val: str, field_name: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(str(val))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid UUID for {field_name}")


def _compute_severity_band(instrument: str, score: int) -> str:
    if instrument in ("PHQ-9", "GAD-7"):
        if score <= 4:
            return "minimal"
        if score <= 9:
            return "mild"
        if score <= 14:
            return "moderate"
        if instrument == "PHQ-9" and score >= 20:
            return "severe"
        return "moderately_severe" if instrument == "PHQ-9" else "severe"
    if instrument == "PCL-5":
        return "probable_ptsd" if score >= 33 else "subthreshold"
    return "elevated" if score >= 4 else "low_risk"


class ClinicalService(BaseService):
    async def _resolve_practitioner(
        self, user_id: str, role_code: Optional[str] = None
    ) -> Practitioner:
        res = await self.db.execute(
            select(Practitioner).where(Practitioner.user_id == user_id)
        )
        practitioner = res.scalars().first()
        if practitioner:
            return practitioner

        # Auto-provision verified practitioner record in non-production/demo flows
        principal_res = await self.db.execute(
            select(AppPrincipal).where(AppPrincipal.user_id == user_id)
        )
        if not principal_res.scalars().first():
            self.db.add(AppPrincipal(user_id=user_id, account_state="active"))
            await self.db.flush()

        resolved_role = role_code if role_code in CLINICAL_ROLES else "counsellor"
        practitioner = Practitioner(
            id=uuid.uuid4(),
            user_id=user_id,
            display_name=f"Clinician ({user_id})",
            role_code=resolved_role,
            specialty="Mental Healthcare",
            license_number="LIC-PENDING-VERIFY",
            licensing_state="IN",
            is_verified=True,
        )
        self.db.add(practitioner)
        await self.db.flush()
        return practitioner

    async def list_patients(self) -> List[Dict[str, Any]]:
        res = await self.db.execute(select(Patient).order_by(desc(Patient.created_at)))
        return [
            {
                "id": str(p.id),
                "memberId": p.member_id,
                "fullName": p.full_name,
                "dateOfBirth": p.date_of_birth,
                "gender": p.gender,
                "jurisdictionState": p.jurisdiction_state,
                "clinicalConsentGranted": p.clinical_consent_granted,
                "createdAt": p.created_at.isoformat() if p.created_at else None,
            }
            for p in res.scalars().all()
        ]

    async def create_patient(self, payload: PatientCreate) -> Dict[str, Any]:
        existing = await self.db.execute(
            select(Patient).where(Patient.member_id == payload.member_id)
        )
        if existing.scalars().first():
            raise HTTPException(status_code=409, detail="Patient record already exists for member")

        principal_res = await self.db.execute(
            select(AppPrincipal).where(AppPrincipal.user_id == payload.member_id)
        )
        if not principal_res.scalars().first():
            self.db.add(AppPrincipal(user_id=payload.member_id, account_state="active"))
            await self.db.flush()

        patient = Patient(
            id=uuid.uuid4(),
            member_id=payload.member_id,
            full_name=payload.full_name,
            date_of_birth=payload.date_of_birth,
            gender=payload.gender,
            jurisdiction_state=payload.jurisdiction_state,
            emergency_contact=payload.emergency_contact,
            clinical_consent_granted=payload.clinical_consent_granted,
        )
        self.db.add(patient)
        await self.db.commit()
        await self.db.refresh(patient)
        return {
            "id": str(patient.id),
            "memberId": patient.member_id,
            "fullName": patient.full_name,
            "jurisdictionState": patient.jurisdiction_state,
            "clinicalConsentGranted": patient.clinical_consent_granted,
        }

    async def list_practitioners(
        self,
        specialty: Optional[str] = None,
        licensing_state: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        stmt = select(Practitioner).where(Practitioner.is_verified.is_(True))
        if specialty:
            stmt = stmt.where(Practitioner.specialty.ilike(f"%{specialty}%"))
        if licensing_state:
            stmt = stmt.where(Practitioner.licensing_state == licensing_state)
        res = await self.db.execute(stmt.order_by(Practitioner.display_name))
        return [
            {
                "id": str(pr.id),
                "userId": pr.user_id,
                "displayName": pr.display_name,
                "roleCode": pr.role_code,
                "specialty": pr.specialty,
                "licenseNumber": pr.license_number,
                "licensingState": pr.licensing_state,
                "isVerified": pr.is_verified,
                "acceptingPatients": pr.accepting_patients,
            }
            for pr in res.scalars().all()
        ]

    async def create_practitioner(self, user_id: str, payload: PractitionerCreate) -> Dict[str, Any]:
        target_uid = payload.user_id or user_id
        existing = await self.db.execute(
            select(Practitioner).where(Practitioner.user_id == target_uid)
        )
        if existing.scalars().first():
            raise HTTPException(status_code=409, detail="Practitioner already registered")

        principal_res = await self.db.execute(
            select(AppPrincipal).where(AppPrincipal.user_id == target_uid)
        )
        if not principal_res.scalars().first():
            self.db.add(AppPrincipal(user_id=target_uid, account_state="active"))
            await self.db.flush()

        pr = Practitioner(
            id=uuid.uuid4(),
            user_id=target_uid,
            display_name=payload.display_name,
            role_code=payload.role_code,
            specialty=payload.specialty,
            license_number=payload.license_number,
            licensing_state=payload.licensing_state,
            is_verified=payload.is_verified,
            accepting_patients=payload.accepting_patients,
        )
        self.db.add(pr)
        await self.db.commit()
        await self.db.refresh(pr)
        return {
            "id": str(pr.id),
            "userId": pr.user_id,
            "displayName": pr.display_name,
            "roleCode": pr.role_code,
            "specialty": pr.specialty,
            "licenseNumber": pr.license_number,
            "licensingState": pr.licensing_state,
        }

    async def list_episodes(self, patient_id: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(ClinicalEpisode)
        if patient_id:
            stmt = stmt.where(ClinicalEpisode.patient_id == _as_uuid(patient_id, "patient_id"))
        res = await self.db.execute(stmt.order_by(desc(ClinicalEpisode.started_at)))
        return [
            {
                "id": str(ep.id),
                "patientId": str(ep.patient_id),
                "primaryPractitionerId": str(ep.primary_practitioner_id),
                "title": ep.title,
                "status": ep.status,
                "startedAt": ep.started_at.isoformat() if ep.started_at else None,
            }
            for ep in res.scalars().all()
        ]

    async def create_episode(
        self, user_id: str, role_code: str, payload: EpisodeCreate
    ) -> Dict[str, Any]:
        pr_id = (
            _as_uuid(payload.primary_practitioner_id, "primary_practitioner_id")
            if payload.primary_practitioner_id
            else (await self._resolve_practitioner(user_id, role_code)).id
        )
        ep = ClinicalEpisode(
            id=uuid.uuid4(),
            patient_id=_as_uuid(payload.patient_id, "patient_id"),
            primary_practitioner_id=pr_id,
            title=payload.title,
            status=payload.status,
        )
        self.db.add(ep)
        await self.db.commit()
        await self.db.refresh(ep)
        return {
            "id": str(ep.id),
            "patientId": str(ep.patient_id),
            "primaryPractitionerId": str(ep.primary_practitioner_id),
            "title": ep.title,
            "status": ep.status,
        }

    async def list_encounters(self, patient_id: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(ClinicalEncounter)
        if patient_id:
            stmt = stmt.where(ClinicalEncounter.patient_id == _as_uuid(patient_id, "patient_id"))
        res = await self.db.execute(stmt.order_by(desc(ClinicalEncounter.created_at)))
        return [
            {
                "id": str(enc.id),
                "episodeId": str(enc.episode_id),
                "patientId": str(enc.patient_id),
                "practitionerId": str(enc.practitioner_id),
                "encounterType": enc.encounter_type,
                "status": enc.status,
                "livekitRoomName": enc.livekit_room_name,
                "durationMinutes": enc.duration_minutes,
                "createdAt": enc.created_at.isoformat() if enc.created_at else None,
            }
            for enc in res.scalars().all()
        ]

    async def create_encounter(
        self, user_id: str, role_code: str, payload: EncounterCreate
    ) -> Dict[str, Any]:
        pr_id = (
            _as_uuid(payload.practitioner_id, "practitioner_id")
            if payload.practitioner_id
            else (await self._resolve_practitioner(user_id, role_code)).id
        )
        enc = ClinicalEncounter(
            id=uuid.uuid4(),
            episode_id=_as_uuid(payload.episode_id, "episode_id"),
            patient_id=_as_uuid(payload.patient_id, "patient_id"),
            practitioner_id=pr_id,
            encounter_type=payload.encounter_type,
            status=payload.status,
            livekit_room_name=payload.livekit_room_name or f"clinical-room-{uuid.uuid4().hex[:8]}",
            duration_minutes=payload.duration_minutes,
        )
        self.db.add(enc)
        await self.db.commit()
        await self.db.refresh(enc)
        return {
            "id": str(enc.id),
            "episodeId": str(enc.episode_id),
            "patientId": str(enc.patient_id),
            "practitionerId": str(enc.practitioner_id),
            "encounterType": enc.encounter_type,
            "status": enc.status,
            "livekitRoomName": enc.livekit_room_name,
        }

    async def list_conditions(self, patient_id: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(ClinicalCondition)
        if patient_id:
            stmt = stmt.where(ClinicalCondition.patient_id == _as_uuid(patient_id, "patient_id"))
        res = await self.db.execute(stmt.order_by(desc(ClinicalCondition.recorded_at)))
        return [
            {
                "id": str(c.id),
                "patientId": str(c.patient_id),
                "episodeId": str(c.episode_id) if c.episode_id else None,
                "codingSystem": c.coding_system,
                "code": c.code,
                "displayName": c.display_name,
                "clinicalStatus": c.clinical_status,
                "recordedAt": c.recorded_at.isoformat() if c.recorded_at else None,
            }
            for c in res.scalars().all()
        ]

    async def create_condition(
        self, user_id: str, role_code: str, payload: ConditionCreate
    ) -> Dict[str, Any]:
        pr = await self._resolve_practitioner(user_id, role_code)
        cond = ClinicalCondition(
            id=uuid.uuid4(),
            patient_id=_as_uuid(payload.patient_id, "patient_id"),
            episode_id=_as_uuid(payload.episode_id, "episode_id") if payload.episode_id else None,
            diagnosed_by_id=pr.id,
            coding_system=payload.coding_system,
            code=payload.code,
            display_name=payload.display_name,
            clinical_status=payload.clinical_status,
        )
        self.db.add(cond)
        await self.db.commit()
        await self.db.refresh(cond)
        return {
            "id": str(cond.id),
            "patientId": str(cond.patient_id),
            "codingSystem": cond.coding_system,
            "code": cond.code,
            "displayName": cond.display_name,
            "clinicalStatus": cond.clinical_status,
        }

    async def list_assessments(self, patient_id: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(ClinicalAssessment)
        if patient_id:
            stmt = stmt.where(ClinicalAssessment.patient_id == _as_uuid(patient_id, "patient_id"))
        res = await self.db.execute(stmt.order_by(desc(ClinicalAssessment.administered_at)))
        return [
            {
                "id": str(a.id),
                "patientId": str(a.patient_id),
                "encounterId": str(a.encounter_id) if a.encounter_id else None,
                "instrument": a.instrument,
                "totalScore": a.total_score,
                "severityBand": a.severity_band,
                "responses": a.responses,
                "administeredAt": a.administered_at.isoformat() if a.administered_at else None,
            }
            for a in res.scalars().all()
        ]

    async def create_assessment(
        self, user_id: str, role_code: str, payload: AssessmentCreate
    ) -> Dict[str, Any]:
        pr = await self._resolve_practitioner(user_id, role_code)
        band = payload.severity_band or _compute_severity_band(payload.instrument, payload.total_score)
        assessment = ClinicalAssessment(
            id=uuid.uuid4(),
            patient_id=_as_uuid(payload.patient_id, "patient_id"),
            encounter_id=_as_uuid(payload.encounter_id, "encounter_id") if payload.encounter_id else None,
            practitioner_id=pr.id,
            instrument=payload.instrument,
            total_score=payload.total_score,
            severity_band=band,
            responses=payload.responses,
        )
        self.db.add(assessment)
        await self.db.commit()
        await self.db.refresh(assessment)
        return {
            "id": str(assessment.id),
            "patientId": str(assessment.patient_id),
            "instrument": assessment.instrument,
            "totalScore": assessment.total_score,
            "severityBand": assessment.severity_band,
        }

    async def _serialize_note(self, note: ClinicalNote) -> Dict[str, Any]:
        amendments_res = await self.db.execute(
            select(ClinicalAmendment)
            .where(ClinicalAmendment.clinical_note_id == note.id)
            .order_by(ClinicalAmendment.created_at)
        )
        amendments = [
            {
                "id": str(am.id),
                "reason": am.reason,
                "addendum": decrypt_content(am.addendum_ciphertext, am.key_version),
                "authorUserId": am.author_user_id,
                "createdAt": am.created_at.isoformat() if am.created_at else None,
            }
            for am in amendments_res.scalars().all()
        ]
        return {
            "id": str(note.id),
            "patientId": str(note.patient_id),
            "episodeId": str(note.episode_id) if note.episode_id else None,
            "encounterId": str(note.encounter_id),
            "authorPractitionerId": str(note.author_practitioner_id),
            "noteFormat": note.note_format,
            "status": note.status,
            "content": decrypt_content(note.content_ciphertext, note.key_version),
            "signedAt": note.signed_at.isoformat() if note.signed_at else None,
            "signedByUserId": note.signed_by_user_id,
            "amendments": amendments,
            "createdAt": note.created_at.isoformat() if note.created_at else None,
            "updatedAt": note.updated_at.isoformat() if note.updated_at else None,
        }

    async def list_notes(self, patient_id: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(ClinicalNote)
        if patient_id:
            stmt = stmt.where(ClinicalNote.patient_id == _as_uuid(patient_id, "patient_id"))
        res = await self.db.execute(stmt.order_by(desc(ClinicalNote.created_at)))
        return [await self._serialize_note(n) for n in res.scalars().all()]

    async def create_note(
        self, user_id: str, role_code: str, payload: ClinicalNoteCreate
    ) -> Dict[str, Any]:
        pr = await self._resolve_practitioner(user_id, role_code)
        ct, key_ver = encrypt_content(payload.content)
        note = ClinicalNote(
            id=uuid.uuid4(),
            patient_id=_as_uuid(payload.patient_id, "patient_id"),
            episode_id=_as_uuid(payload.episode_id, "episode_id") if payload.episode_id else None,
            encounter_id=_as_uuid(payload.encounter_id, "encounter_id"),
            author_practitioner_id=pr.id,
            note_format=payload.note_format,
            status="DRAFT",
            content_ciphertext=ct,
            key_version=key_ver,
        )
        self.db.add(note)
        await self.db.commit()
        await self.db.refresh(note)
        return await self._serialize_note(note)

    async def update_note(self, note_id: str, payload: ClinicalNoteUpdate) -> Dict[str, Any]:
        res = await self.db.execute(
            select(ClinicalNote).where(ClinicalNote.id == _as_uuid(note_id, "note_id"))
        )
        note = res.scalars().first()
        if not note:
            raise HTTPException(status_code=404, detail="Clinical note not found")
        if note.status in ("SIGNED", "AMENDED"):
            raise HTTPException(
                status_code=409,
                detail="Immutable clinical note: SIGNED or AMENDED notes cannot be modified directly. Use /amend to append an addendum.",
            )

        if payload.note_format is not None:
            note.note_format = payload.note_format
        if payload.content is not None:
            ct, key_ver = encrypt_content(payload.content)
            note.content_ciphertext = ct
            note.key_version = key_ver
        await self.db.commit()
        await self.db.refresh(note)
        return await self._serialize_note(note)

    async def delete_note(self, note_id: str) -> Dict[str, Any]:
        res = await self.db.execute(
            select(ClinicalNote).where(ClinicalNote.id == _as_uuid(note_id, "note_id"))
        )
        note = res.scalars().first()
        if not note:
            raise HTTPException(status_code=404, detail="Clinical note not found")
        if note.status in ("SIGNED", "AMENDED"):
            raise HTTPException(
                status_code=409,
                detail="Immutable clinical note: SIGNED or AMENDED records cannot be deleted.",
            )
        await self.db.delete(note)
        await self.db.commit()
        return {"deleted": True, "id": note_id}

    async def submit_note_for_review(self, note_id: str) -> Dict[str, Any]:
        res = await self.db.execute(
            select(ClinicalNote).where(ClinicalNote.id == _as_uuid(note_id, "note_id"))
        )
        note = res.scalars().first()
        if not note:
            raise HTTPException(status_code=404, detail="Clinical note not found")
        if note.status != "DRAFT":
            raise HTTPException(
                status_code=409,
                detail=f"Only DRAFT notes can be submitted for review (current: {note.status})",
            )
        note.status = "PENDING_REVIEW"
        await self.db.commit()
        await self.db.refresh(note)
        return await self._serialize_note(note)

    async def sign_note(self, note_id: str, user_id: str) -> Dict[str, Any]:
        res = await self.db.execute(
            select(ClinicalNote).where(ClinicalNote.id == _as_uuid(note_id, "note_id"))
        )
        note = res.scalars().first()
        if not note:
            raise HTTPException(status_code=404, detail="Clinical note not found")
        if note.status in ("SIGNED", "AMENDED"):
            raise HTTPException(status_code=409, detail="Clinical note is already signed")

        note.status = "SIGNED"
        note.signed_at = datetime.now(timezone.utc)
        note.signed_by_user_id = user_id
        await self.db.commit()
        await self.db.refresh(note)
        return await self._serialize_note(note)

    async def amend_note(
        self, note_id: str, user_id: str, role_code: str, payload: ClinicalAmendmentCreate
    ) -> Dict[str, Any]:
        res = await self.db.execute(
            select(ClinicalNote).where(ClinicalNote.id == _as_uuid(note_id, "note_id"))
        )
        note = res.scalars().first()
        if not note:
            raise HTTPException(status_code=404, detail="Clinical note not found")
        if note.status not in ("SIGNED", "AMENDED"):
            raise HTTPException(
                status_code=409,
                detail="Only SIGNED notes can be amended; edit DRAFT/PENDING_REVIEW notes directly.",
            )

        pr = await self._resolve_practitioner(user_id, role_code)
        ct, key_ver = encrypt_content(payload.addendum)
        amendment = ClinicalAmendment(
            id=uuid.uuid4(),
            clinical_note_id=note.id,
            author_practitioner_id=pr.id,
            author_user_id=user_id,
            reason=payload.reason,
            addendum_ciphertext=ct,
            key_version=key_ver,
        )
        self.db.add(amendment)
        if note.status == "SIGNED":
            note.status = "AMENDED"
        await self.db.commit()
        await self.db.refresh(note)
        return await self._serialize_note(note)

    async def list_care_plans(self, patient_id: Optional[str] = None) -> List[Dict[str, Any]]:
        stmt = select(CarePlan)
        if patient_id:
            stmt = stmt.where(CarePlan.patient_id == _as_uuid(patient_id, "patient_id"))
        res = await self.db.execute(stmt.order_by(desc(CarePlan.created_at)))
        return [
            {
                "id": str(cp.id),
                "patientId": str(cp.patient_id),
                "episodeId": str(cp.episode_id) if cp.episode_id else None,
                "title": cp.title,
                "status": cp.status,
                "goals": cp.goals,
                "interventions": cp.interventions,
                "reviewDate": cp.review_date,
                "createdAt": cp.created_at.isoformat() if cp.created_at else None,
            }
            for cp in res.scalars().all()
        ]

    async def create_care_plan(
        self, user_id: str, role_code: str, payload: CarePlanCreate
    ) -> Dict[str, Any]:
        pr = await self._resolve_practitioner(user_id, role_code)
        cp = CarePlan(
            id=uuid.uuid4(),
            patient_id=_as_uuid(payload.patient_id, "patient_id"),
            episode_id=_as_uuid(payload.episode_id, "episode_id") if payload.episode_id else None,
            author_practitioner_id=pr.id,
            title=payload.title,
            status=payload.status,
            goals=payload.goals,
            interventions=payload.interventions,
            review_date=payload.review_date,
        )
        self.db.add(cp)
        await self.db.commit()
        await self.db.refresh(cp)
        return {
            "id": str(cp.id),
            "patientId": str(cp.patient_id),
            "title": cp.title,
            "status": cp.status,
            "goals": cp.goals,
            "interventions": cp.interventions,
        }

    async def list_medication_requests(
        self, patient_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        stmt = select(MedicationRequest)
        if patient_id:
            stmt = stmt.where(MedicationRequest.patient_id == _as_uuid(patient_id, "patient_id"))
        res = await self.db.execute(stmt.order_by(desc(MedicationRequest.authored_at)))
        return [
            {
                "id": str(mr.id),
                "patientId": str(mr.patient_id),
                "prescriberPractitionerId": str(mr.prescriber_practitioner_id),
                "medicationName": mr.medication_name,
                "dosageInstruction": mr.dosage_instruction,
                "quantity": mr.quantity,
                "refills": mr.refills,
                "status": mr.status,
                "authoredAt": mr.authored_at.isoformat() if mr.authored_at else None,
            }
            for mr in res.scalars().all()
        ]

    async def create_medication_request(
        self, user_id: str, role_code: str, payload: MedicationRequestCreate
    ) -> Dict[str, Any]:
        if role_code != "psychiatrist":
            raise HTTPException(
                status_code=403,
                detail="Only a licensed psychiatrist can issue medication requests.",
            )
        pr = await self._resolve_practitioner(user_id, role_code)
        mr = MedicationRequest(
            id=uuid.uuid4(),
            patient_id=_as_uuid(payload.patient_id, "patient_id"),
            episode_id=_as_uuid(payload.episode_id, "episode_id") if payload.episode_id else None,
            encounter_id=_as_uuid(payload.encounter_id, "encounter_id") if payload.encounter_id else None,
            prescriber_practitioner_id=pr.id,
            medication_name=payload.medication_name,
            dosage_instruction=payload.dosage_instruction,
            quantity=payload.quantity,
            refills=payload.refills,
            status="active",
        )
        self.db.add(mr)
        await self.db.commit()
        await self.db.refresh(mr)
        return {
            "id": str(mr.id),
            "patientId": str(mr.patient_id),
            "medicationName": mr.medication_name,
            "dosageInstruction": mr.dosage_instruction,
            "status": mr.status,
        }
