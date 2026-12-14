# PeerCove — Multi-Agent AI Voice & Chat Engine (Engine 2)

The **Multi-Agent Intelligence & Orchestration Engine (Port `8018`)** for PeerCove. It operates strictly within **non-clinical Peer Support boundaries** (AI Self-Help & Verified Peer Listeners — never doctors, therapists, or clinical diagnoses).

---

## 1. Three-Engine Pattern & Zero Direct DB Access

```
┌─────────────────────────────────────────────────────────────────────────┐
│ ENGINE 1: PROCESS & ORCHESTRATION (LangGraph StateGraph :8018)          │
│ • 7-Node Stepped-Care Routing • Checkpointing (Memory + Engine 3 PG)    │
│ • Asynchronous Human-in-the-Loop Suspend & Resume (Listener Saga)       │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │ HTTP/JSON & JSON-RPC (MindSpaceMCPClient)
┌────────────────────────────────────▼────────────────────────────────────┐
│ ENGINE 2: INTELLIGENCE ENGINE (7 Subagents + Safety Sentinel <2ms)      │
│ ⚡ safety_sentinel_node -> intake | pathway | companion | peer_matcher  │
│                          -> coordination (Peer Rooms Only) | followup   │
└────────────────────────────────────┬────────────────────────────────────┘
                                     │ Authenticated REST / MCP (/mcp/call)
┌────────────────────────────────────▼────────────────────────────────────┐
│ ENGINE 3: HEALTH DATA ENGINE (FastAPI :8080 + PostgreSQL :5433)         │
│ • Zero Direct SQL Access for AI • AES-256-GCM Envelope Encryption       │
│ • Typed MCP Suites & Durable Checkpoints (`agent_checkpoints`)          │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Subagent Routing & Responsibilities (Strictly Peer-Listener-Only)

| Node | File | Responsibility & Trigger | MCP Tools / Integration |
|---|---|---|---|
| **Safety Sentinel** | `src/nodes/safety_sentinel.py` | `<2ms` deterministic multilingual crisis regex gate (bypasses LLM) | `trigger_crisis_escalation`, `create_safety_incident_case` (Helplines: `14416`, `112`, `988`) |
| **Intake Agent** | `src/nodes/intake_agent.py` | Multi-language onboarding & active listening | `record_intake_response` |
| **Pathway Agent** | `src/nodes/pathway_agent.py` | Assigns `Tier 1` (Self-Help) or `Tier 2` (Verified Peer Listener) | `calculate_triage_score`, `update_care_tier` |
| **Companion Agent** | `src/nodes/companion_agent.py` | 4-7-8 breathing, 5-4-3-2-1 grounding, journaling prompts | Non-blocking wellbeing logging via MCP/Core API |
| **Peer Matcher Agent** | `src/nodes/matcher_agent.py` | Queries verified Peer Listeners & suspends saga (`AWAITING_HUMAN_ACCEPTANCE`) | `query_available_listeners`, `request_listener_match`, `/api/v1/sagas/{id}/resume` |
| **Coordination Agent** | `src/nodes/coordination_agent.py` | Guides **Peer Listening Room** scheduling (Video/Voice/Text — Peer Listeners only) | `query_provider_availability` |
| **Follow-up Agent** | `src/nodes/followup_agent.py` | Longitudinal mood & personal goal check-ins | `fetch_member_history` |

---

## 3. Observability, PII Redaction & Durable Checkpointing

- **Prometheus Metrics (`GET /metrics`):** `mindspace_safety_sentinel_latency_seconds`, `mindspace_circuit_breaker_trips_total`, `mindspace_agent_execution_latency_seconds`, `mindspace_saga_wait_duration_seconds`, `mindspace_active_suspended_sagas`.
- **PII Redaction (`src/observability/redactor.py`):** `PIIRedactor` & `PIIRedactingFilter` scrub emails, phone numbers, and IDs from telemetry spans and logs before export.
- **Checkpointing (`src/orchestrator.py`):** Uses LangGraph `MemorySaver` (or `PostgresSaver`/`RedisSaver` via `CHECKPOINTER_BACKEND`) mirrored asynchronously/rehydrated via Engine 3 `/api/v1/orchestration/checkpoints/{thread_id}` (`agent_checkpoints` table in PostgreSQL).

---

## 4. Run & Test Commands

```powershell
# Start Agent service (and optional Prometheus + Jaeger observability stack)
cd agents
docker compose up -d
docker compose --profile observability up -d

# Run Safety, Orchestrator & Observability tests
uv run pytest -v
uv run pytest tests/test_safety_sentinel.py -v
```
