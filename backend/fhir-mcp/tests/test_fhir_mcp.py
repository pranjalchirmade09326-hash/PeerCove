from fastapi.testclient import TestClient
from app.main import app


client = TestClient(app)


def test_mcp_jsonrpc_2_0_tools_and_dispatch():
    tools = client.get("/mcp/tools")
    assert tools.status_code == 200
    methods = {t["method"] for t in tools.json()["tools"]}
    assert "mindspace-listener/request_listener_assignment" in methods
    assert "mindspace-scheduling/find_verified_therapists" in methods
    assert "mindspace-safety/trigger_safety_escalation" in methods

    resp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "method": "mindspace-listener/request_listener_assignment",
            "params": {
                "member_id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
                "listener_id": "e4f5a6b7-8901-2345-6789-0123456789ab",
                "topic_summary": "Academic stress",
            },
            "id": "mcp-req-104",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == "mcp-req-104"
    assert body["result"]["saga_status"] == "AWAITING_HUMAN_ACCEPTANCE"

    therapists = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "method": "mindspace-scheduling/find_verified_therapists",
            "params": {"specialty": "CBT"},
            "id": "mcp-req-105",
        },
    )
    assert therapists.status_code == 200
    assert "therapists" in therapists.json()["result"]
