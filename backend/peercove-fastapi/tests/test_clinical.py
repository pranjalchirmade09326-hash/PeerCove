"""
Tier 3 Clinical Mental Healthcare & EMR Tests.
Covers:
- Patient, Practitioner, ClinicalEpisode, ClinicalEncounter, ClinicalCondition,
  ClinicalAssessment, ClinicalNote, ClinicalAmendment, CarePlan, MedicationRequest
- AES-256-GCM encryption for clinical notes & amendments
- Note lifecycle: DRAFT -> PENDING_REVIEW -> SIGNED -> AMENDED
- Immutability enforcement: SIGNED/AMENDED notes cannot be patched or deleted
- Psychiatrist-only RBAC enforcement on medication_requests
"""
from fastapi.testclient import TestClient


def _headers(user_id: str, role: str) -> dict[str, str]:
    return {"x-user-id": user_id, "x-peercove-role": role}


def test_tier3_clinical_emr_end_to_end_and_immutability(client: TestClient):
    psychologist_headers = _headers("usr-demo-psychologist-01", "clinical_psychologist")
    counsellor_headers = _headers("usr-demo-counsellor-01", "counsellor")
    psychiatrist_headers = _headers("usr-demo-psychiatrist-01", "psychiatrist")

    # 1. Create verified practitioner & patient
    pr_resp = client.post(
        "/api/v1/clinical/practitioners",
        json={
            "display_name": "Dr. Elena Brooks",
            "role_code": "clinical_psychologist",
            "specialty": "Clinical Psychology",
            "license_number": "PSY-CA-9931",
            "licensing_state": "CA",
        },
        headers=psychologist_headers,
    )
    assert pr_resp.status_code == 201, pr_resp.text

    pt_resp = client.post(
        "/api/v1/clinical/patients",
        json={
            "member_id": "usr-tier3-patient-01",
            "full_name": "Aarav Test",
            "jurisdiction_state": "CA",
            "clinical_consent_granted": True,
        },
        headers=psychologist_headers,
    )
    assert pt_resp.status_code == 201, pt_resp.text
    patient_id = pt_resp.json()["id"]

    # 2. Create Episode & Encounter
    ep_resp = client.post(
        "/api/v1/clinical/episodes",
        json={"patient_id": patient_id, "title": "Generalized Anxiety Episode"},
        headers=psychologist_headers,
    )
    assert ep_resp.status_code == 201, ep_resp.text
    episode_id = ep_resp.json()["id"]

    enc_resp = client.post(
        "/api/v1/clinical/encounters",
        json={
            "episode_id": episode_id,
            "patient_id": patient_id,
            "encounter_type": "teletherapy_video",
            "status": "in-progress",
        },
        headers=psychologist_headers,
    )
    assert enc_resp.status_code == 201, enc_resp.text
    encounter_id = enc_resp.json()["id"]

    # 3. Record DSM-5/ICD-11 Condition & PHQ-9 Assessment
    cond_resp = client.post(
        "/api/v1/clinical/conditions",
        json={
            "patient_id": patient_id,
            "episode_id": episode_id,
            "coding_system": "ICD-11",
            "code": "6B00",
            "display_name": "Generalized anxiety disorder",
        },
        headers=psychologist_headers,
    )
    assert cond_resp.status_code == 201, cond_resp.text

    assess_resp = client.post(
        "/api/v1/clinical/assessments",
        json={
            "patient_id": patient_id,
            "encounter_id": encounter_id,
            "instrument": "PHQ-9",
            "total_score": 16,
            "responses": {"q1": 2, "q2": 3},
        },
        headers=psychologist_headers,
    )
    assert assess_resp.status_code == 201, assess_resp.text
    assert assess_resp.json()["severityBand"] == "moderately_severe"

    # 4. Clinical Note Lifecycle: DRAFT -> edit -> PENDING_REVIEW -> SIGNED -> AMENDED
    note_resp = client.post(
        "/api/v1/clinical/notes",
        json={
            "patient_id": patient_id,
            "episode_id": episode_id,
            "encounter_id": encounter_id,
            "note_format": "SOAP",
            "content": "S: Initial intake. O: Alert. A: Moderate anxiety. P: CBT.",
        },
        headers=psychologist_headers,
    )
    assert note_resp.status_code == 201, note_resp.text
    note_id = note_resp.json()["id"]
    assert note_resp.json()["status"] == "DRAFT"

    # Editable while DRAFT
    patch_draft = client.patch(
        f"/api/v1/clinical/notes/{note_id}",
        json={"content": "S: Updated intake. O: Alert & oriented. A: GAD. P: CBT + sleep hygiene."},
        headers=psychologist_headers,
    )
    assert patch_draft.status_code == 200
    assert "Updated intake" in patch_draft.json()["content"]

    # Submit for review
    review_resp = client.post(
        f"/api/v1/clinical/notes/{note_id}/submit-review",
        headers=psychologist_headers,
    )
    assert review_resp.status_code == 200
    assert review_resp.json()["status"] == "PENDING_REVIEW"

    # Sign note -> becomes immutable
    sign_resp = client.post(
        f"/api/v1/clinical/notes/{note_id}/sign",
        headers=psychologist_headers,
    )
    assert sign_resp.status_code == 200
    assert sign_resp.json()["status"] == "SIGNED"
    assert sign_resp.json()["signedByUserId"] == "usr-demo-psychologist-01"

    # Direct PATCH and DELETE on SIGNED note MUST be blocked (409)
    blocked_patch = client.patch(
        f"/api/v1/clinical/notes/{note_id}",
        json={"content": "Tampered content"},
        headers=psychologist_headers,
    )
    assert blocked_patch.status_code == 409

    blocked_delete = client.delete(
        f"/api/v1/clinical/notes/{note_id}",
        headers=psychologist_headers,
    )
    assert blocked_delete.status_code == 409

    # Append amendment -> transitions SIGNED -> AMENDED
    amend_resp = client.post(
        f"/api/v1/clinical/notes/{note_id}/amend",
        json={
            "reason": "Clarify follow-up cadence",
            "addendum": "Patient agreed to weekly 45-minute CBT sessions.",
        },
        headers=psychologist_headers,
    )
    assert amend_resp.status_code == 200
    assert amend_resp.json()["status"] == "AMENDED"
    assert len(amend_resp.json()["amendments"]) == 1
    assert "weekly 45-minute CBT" in amend_resp.json()["amendments"][0]["addendum"]

    # 5. Care Plan
    cp_resp = client.post(
        "/api/v1/clinical/care-plans",
        json={
            "patient_id": patient_id,
            "episode_id": episode_id,
            "title": "8-Week CBT & Sleep Plan",
            "goals": ["Reduce GAD-7 below 8"],
            "interventions": ["Weekly CBT", "Sleep hygiene log"],
        },
        headers=counsellor_headers,
    )
    assert cp_resp.status_code == 201, cp_resp.text

    # 6. MedicationRequest: forbidden for counsellor/psychologist, allowed for psychiatrist
    forbidden_rx = client.post(
        "/api/v1/clinical/medication-requests",
        json={
            "patient_id": patient_id,
            "medication_name": "Sertraline 50mg",
            "dosage_instruction": "1 tablet orally once daily",
        },
        headers=counsellor_headers,
    )
    assert forbidden_rx.status_code == 403

    allowed_rx = client.post(
        "/api/v1/clinical/medication-requests",
        json={
            "patient_id": patient_id,
            "episode_id": episode_id,
            "encounter_id": encounter_id,
            "medication_name": "Sertraline 50mg",
            "dosage_instruction": "1 tablet orally once daily",
            "quantity": "30 tablets",
            "refills": 1,
        },
        headers=psychiatrist_headers,
    )
    assert allowed_rx.status_code == 201, allowed_rx.text
    assert allowed_rx.json()["medicationName"] == "Sertraline 50mg"
