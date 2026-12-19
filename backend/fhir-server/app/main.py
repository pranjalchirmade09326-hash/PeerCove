"""
PeerCove Auxiliary HL7 FHIR R4 REST API (Port 8000).

Supports standard FHIR R4 resources (Patient, Practitioner, PractitionerRole,
EpisodeOfCare, Encounter, Condition, QuestionnaireResponse, Composition,
DocumentReference, CarePlan, MedicationRequest, Observation, Appointment,
Schedule, Slot, Organization, Location, HealthcareService, DiagnosticReport,
ServiceRequest) plus terminology lookup endpoints.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

SUPPORTED_FHIR_RESOURCES = {
    "Patient",
    "Practitioner",
    "PractitionerRole",
    "EpisodeOfCare",
    "Encounter",
    "Condition",
    "QuestionnaireResponse",
    "Composition",
    "DocumentReference",
    "CarePlan",
    "MedicationRequest",
    "Observation",
    "Appointment",
    "Schedule",
    "Slot",
    "Organization",
    "Location",
    "HealthcareService",
    "DiagnosticReport",
    "ServiceRequest",
}

TERMINOLOGY_CONCEPTS = [
    {"system": "http://hl7.org/fhir/sid/icd-11", "code": "6B00", "display": "Generalized anxiety disorder"},
    {"system": "http://hl7.org/fhir/sid/icd-11", "code": "6A70", "display": "Single episode depressive disorder"},
    {"system": "http://hl7.org/fhir/sid/icd-11", "code": "6B40", "display": "Post traumatic stress disorder"},
    {"system": "http://loinc.org", "code": "44249-1", "display": "PHQ-9 quick depression assessment panel"},
    {"system": "http://loinc.org", "code": "69737-5", "display": "Generalized anxiety disorder 7 item (GAD-7)"},
    {"system": "http://snomed.info/sct", "code": "228557008", "display": "Cognitive behavioral therapy"},
]

_STORE: Dict[str, Dict[str, Dict[str, Any]]] = {rt: {} for rt in SUPPORTED_FHIR_RESOURCES}

app = FastAPI(
    title="PeerCove FHIR R4 Server",
    version="1.0.0",
    description="Auxiliary HL7 FHIR R4 REST API",
)


def _fhir_response(payload: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content=payload,
        status_code=status_code,
        media_type="application/fhir+json",
    )


@app.get("/health")
@app.get("/health/ready")
def health():
    return {
        "status": "ok",
        "service": "fhir-server",
        "fhirVersion": "4.0.1",
        "resourceTypes": sorted(SUPPORTED_FHIR_RESOURCES),
    }


@app.get("/fhir/metadata")
def capability_statement():
    return _fhir_response({
        "resourceType": "CapabilityStatement",
        "status": "active",
        "date": datetime.now(timezone.utc).isoformat(),
        "kind": "instance",
        "fhirVersion": "4.0.1",
        "format": ["application/fhir+json", "application/json"],
        "rest": [
            {
                "mode": "server",
                "resource": [{"type": rt} for rt in sorted(SUPPORTED_FHIR_RESOURCES)],
            }
        ],
    })


@app.get("/api/v1/terminology/search")
@app.get("/api/v1/terminology/concepts")
def search_terminology(q: Optional[str] = Query(default=None), system: Optional[str] = Query(default=None)):
    results = TERMINOLOGY_CONCEPTS
    if system:
        results = [c for c in results if system.lower() in c["system"].lower()]
    if q:
        ql = q.lower()
        results = [c for c in results if ql in c["code"].lower() or ql in c["display"].lower()]
    return {"concepts": results, "total": len(results)}


@app.get("/fhir/{resource_type}")
def search_resources(resource_type: str, request: Request):
    if resource_type not in SUPPORTED_FHIR_RESOURCES:
        raise HTTPException(status_code=404, detail=f"Unsupported FHIR resource: {resource_type}")
    items = list(_STORE[resource_type].values())
    for key, val in request.query_params.items():
        items = [r for r in items if str(r.get(key, "")).lower() == val.lower()]
    return _fhir_response({
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(items),
        "entry": [{"resource": item} for item in items],
    })


@app.post("/fhir/{resource_type}", status_code=201)
def create_resource(resource_type: str, payload: Dict[str, Any]):
    if resource_type not in SUPPORTED_FHIR_RESOURCES:
        raise HTTPException(status_code=404, detail=f"Unsupported FHIR resource: {resource_type}")
    rid = str(payload.get("id") or uuid.uuid4())
    resource = {
        **payload,
        "resourceType": resource_type,
        "id": rid,
        "meta": {
            **(payload.get("meta") or {}),
            "lastUpdated": datetime.now(timezone.utc).isoformat(),
            "versionId": "1",
        },
    }
    _STORE[resource_type][rid] = resource
    return _fhir_response(resource, status_code=201)


@app.get("/fhir/{resource_type}/{resource_id}")
def read_resource(resource_type: str, resource_id: str):
    if resource_type not in SUPPORTED_FHIR_RESOURCES:
        raise HTTPException(status_code=404, detail=f"Unsupported FHIR resource: {resource_type}")
    item = _STORE[resource_type].get(resource_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"{resource_type}/{resource_id} not found")
    return _fhir_response(item)


@app.put("/fhir/{resource_type}/{resource_id}")
def update_resource(resource_type: str, resource_id: str, payload: Dict[str, Any]):
    if resource_type not in SUPPORTED_FHIR_RESOURCES:
        raise HTTPException(status_code=404, detail=f"Unsupported FHIR resource: {resource_type}")
    existing = _STORE[resource_type].get(resource_id)
    prev_ver = int((existing or {}).get("meta", {}).get("versionId", "0"))
    resource = {
        **payload,
        "resourceType": resource_type,
        "id": resource_id,
        "meta": {
            **(payload.get("meta") or {}),
            "lastUpdated": datetime.now(timezone.utc).isoformat(),
            "versionId": str(prev_ver + 1),
        },
    }
    _STORE[resource_type][resource_id] = resource
    return _fhir_response(resource)
