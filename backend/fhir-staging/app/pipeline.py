"""
PeerCove Auxiliary FHIR Document Staging Pipeline.

Transforms unstructured clinical/intake documents into staged HL7 FHIR R4
DocumentReference and Composition bundles for ingestion into fhir-server.
"""
import base64
from datetime import datetime, timezone
import os
from typing import Any, Dict
import uuid

import httpx

FHIR_SERVER_URL = os.getenv("FHIR_SERVER_URL", "http://localhost:8000").rstrip("/")


def stage_document(
    patient_id: str,
    title: str,
    raw_text: str,
    author_id: str = "system-staging",
    document_type: str = "clinical-note",
) -> Dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    encoded = base64.b64encode(raw_text.encode("utf-8")).decode("ascii")
    doc_ref = {
        "resourceType": "DocumentReference",
        "id": str(uuid.uuid4()),
        "status": "current",
        "type": {"text": document_type},
        "subject": {"reference": f"Patient/{patient_id}"},
        "author": [{"reference": f"Practitioner/{author_id}"}],
        "date": now_iso,
        "description": title,
        "content": [
            {
                "attachment": {
                    "contentType": "text/plain",
                    "data": encoded,
                    "title": title,
                }
            }
        ],
    }
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [{"resource": doc_ref}],
    }


async def push_staged_bundle(bundle: Dict[str, Any], authorization: str | None = None) -> Dict[str, Any]:
    headers = {"Content-Type": "application/fhir+json"}
    if authorization:
        headers["Authorization"] = authorization
    results = []
    async with httpx.AsyncClient(timeout=5.0) as client:
        for entry in bundle.get("entry", []):
            res = entry.get("resource", {})
            rt = res.get("resourceType", "DocumentReference")
            resp = await client.post(f"{FHIR_SERVER_URL}/fhir/{rt}", json=res, headers=headers)
            resp.raise_for_status()
            results.append(resp.json())
    return {"staged": len(results), "resources": results}
