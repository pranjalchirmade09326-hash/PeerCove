from fastapi.testclient import TestClient
from app.main import app


client = TestClient(app)


def test_fhir_r4_crud_and_terminology():
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["fhirVersion"] == "4.0.1"

    cap = client.get("/fhir/metadata")
    assert cap.status_code == 200
    assert cap.headers["content-type"].startswith("application/fhir+json")
    assert cap.json()["resourceType"] == "CapabilityStatement"

    created = client.post(
        "/fhir/Patient",
        json={"name": [{"family": "Sol", "given": ["Mira"]}], "active": True},
    )
    assert created.status_code == 201
    pid = created.json()["id"]

    fetched = client.get(f"/fhir/Patient/{pid}")
    assert fetched.status_code == 200
    assert fetched.json()["resourceType"] == "Patient"

    bundle = client.get("/fhir/Patient")
    assert bundle.status_code == 200
    assert bundle.json()["resourceType"] == "Bundle"
    assert bundle.json()["total"] >= 1

    term = client.get("/api/v1/terminology/search?q=anxiety")
    assert term.status_code == 200
    assert term.json()["total"] >= 1
