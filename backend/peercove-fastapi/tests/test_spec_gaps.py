import uuid
from fastapi.testclient import TestClient

from app.core.event_bus import dispatch_temporal_workflow, publish_outbox_event
from tests.conftest import run_async


def test_intake_consent_alias_and_idempotency_correlation_headers(client: TestClient):
    headers = {"x-user-id": "usr-demo-member-01", "x-peercove-role": "member"}

    # Invalid x-idempotency-key returns 400 with x-correlation-id
    bad_idem = client.post(
        "/api/v1/intakes/consent",
        json={"consent_type": "intake_processing", "granted": True},
        headers={**headers, "x-idempotency-key": "not-a-uuidv4"},
    )
    assert bad_idem.status_code == 400
    assert "x-correlation-id" in bad_idem.headers

    # Valid UUIDv4 x-idempotency-key succeeds and replays on duplicate POST
    idem_key = str(uuid.uuid4())
    corr_id = str(uuid.uuid4())
    first = client.post(
        "/api/v1/intakes/consent",
        json={"consent_type": "intake_processing", "granted": True},
        headers={**headers, "x-idempotency-key": idem_key, "x-correlation-id": corr_id},
    )
    assert first.status_code in (200, 201), first.text
    assert first.headers.get("x-correlation-id") == corr_id
    assert first.headers.get("x-idempotency-key") == idem_key

    second = client.post(
        "/api/v1/intakes/consent",
        json={"consent_type": "intake_processing", "granted": True},
        headers={**headers, "x-idempotency-key": idem_key, "x-correlation-id": corr_id},
    )
    assert second.status_code == first.status_code
    assert second.headers.get("X-Idempotent-Replay") == "true"
    assert second.json() == first.json()


def test_event_bus_and_temporal_adapters_fallback():
    pub = run_async(
        publish_outbox_event(
            event_type="peer.match.accepted",
            aggregate_type="listener_match",
            aggregate_id="m-1",
            payload={"ok": True},
        )
    )
    assert pub["published"] is True
    assert pub["mode"] in ("in_process", "redis")

    wf = run_async(
        dispatch_temporal_workflow(
            workflow_name="peer_match_saga",
            workflow_id="wf-1",
            payload={"member_id": "usr-demo-member-01"},
        )
    )
    assert wf["temporal_workflow_id"] == "wf-1"
    assert wf["mode"] in ("db_backed", "temporal")
