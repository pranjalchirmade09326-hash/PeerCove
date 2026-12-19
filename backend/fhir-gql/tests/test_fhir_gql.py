from fastapi.testclient import TestClient
from app.main import app


client = TestClient(app)


def test_fhir_gql_health_and_unknown_slug():
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["service"] == "fhir-gql"

    unknown = client.get("/api/v1/unknown_resource")
    assert unknown.status_code == 404
