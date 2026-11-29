"""
MindSpace Observability Metrics Collector.
Tracks Latencies, Token Consumption, Safety Circuit Breakers, and Saga Lifecycles.
"""
from prometheus_client import Counter, Histogram, Gauge

# Safety & Latency SLAs
SAFETY_SENTINEL_LATENCY = Histogram(
    "mindspace_safety_sentinel_latency_seconds",
    "Latency of deterministic non-LLM safety sentinel check",
    buckets=[0.001, 0.002, 0.005, 0.010, 0.050],  # Targets < 2ms SLA
)

CIRCUIT_BREAKER_TRIPS = Counter(
    "mindspace_circuit_breaker_trips_total",
    "Total count of crisis sentinel interceptions",
    ["urgency_level", "trigger_category"],
)

# Agent Performance Metrics
AGENT_EXECUTION_LATENCY = Histogram(
    "mindspace_agent_execution_latency_seconds",
    "Latency per agent execution step",
    ["agent_name", "node_type"],
)

TOKEN_USAGE_COUNTER = Counter(
    "mindspace_agent_token_usage_total",
    "Total LLM token consumption across agents",
    ["agent_name", "token_type"],  # token_type: prompt | completion
)

# Human-in-the-Loop Saga Metrics
SAGA_WAIT_DURATION = Histogram(
    "mindspace_saga_wait_duration_seconds",
    "Time spent awaiting human listener acceptance",
    buckets=[10, 30, 60, 300, 900, 1800],
)

SAGA_STATE_GAUGE = Gauge(
    "mindspace_active_suspended_sagas",
    "Number of workflows currently suspended awaiting human actions",
)
