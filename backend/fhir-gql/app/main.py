"""
PeerCove Auxiliary FHIR Middleware Service (Port 8001).

Bridges frontend workflow REST (/api/v1/...) and GraphQL (/graphql) requests
to fhir-server (:8000) with Bearer token forwarding.
"""
import os
from typing import Any, Dict, Optional

import httpx
from fastapi import FastAPI, Header, HTTPException, Request

FHIR_SERVER_URL = os.getenv("FHIR_SERVER_URL", "http://localhost:8000").rstrip("/")

RESOURCE_MAP = {
    "patients": "Patient",
    "practitioners": "Practitioner",
    "encounters": "Encounter",
    "conditions": "Condition",
    "observations": "Observation",
    "appointments": "Appointment",
    "careplans": "CarePlan",
    "medicationrequests": "MedicationRequest",
}

app = FastAPI(title="PeerCove FHIR GQL Middleware", version="1.0.0")


@app.get("/health")
def health():
    return {"status": "ok", "service": "fhir-gql", "upstream": FHIR_SERVER_URL}


@app.post("/graphql")
async def graphql_bridge(
    payload: Dict[str, Any],
    authorization: Optional[str] = Header(default=None),
):
    query = str(payload.get("query") or "")
    variables = payload.get("variables") or {}
    resource_type = variables.get("resourceType") or ("Practitioner" if "practitioner" in query.lower() else "Patient")
    headers = {"Authorization": authorization} if authorization else {}
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{FHIR_SERVER_URL}/fhir/{resource_type}", headers=headers)
            return {"data": {resource_type: resp.json()}}
    except Exception as exc:
        return {"data": None, "errors": [{"message": str(exc)}]}


@app.api_route("/api/v1/{resource_slug}", methods=["GET", "POST"])
async def rest_bridge(
    resource_slug: str,
    request: Request,
    authorization: Optional[str] = Header(default=None),
):
    fhir_type = RESOURCE_MAP.get(resource_slug.lower())
    if not fhir_type:
        raise HTTPException(status_code=404, detail=f"Unknown FHIR resource slug: {resource_slug}")
    headers = {"Authorization": authorization} if authorization else {}
    body = await request.json() if request.method == "POST" else None
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.request(
            request.method,
            f"{FHIR_SERVER_URL}/fhir/{fhir_type}",
            params=dict(request.query_params),
            json=body,
            headers=headers,
        )
        return resp.json()
