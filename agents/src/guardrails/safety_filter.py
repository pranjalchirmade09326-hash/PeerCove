"""
Post-Generation Safety & Non-Clinical Boundary Guardrails (PHA DE & Guardrails).

Enforces PeerCove's strict non-clinical peer support boundary on all generated
assistant messages:
1. Intercepts diagnostic claims, prescription/dosage instructions, and clinician impersonation.
2. Scrubs accidental PII via PIIRedactor.
3. Ensures crisis escalation language is never suppressed.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from src.observability.redactor import PIIRedactor
from src.state import MindSpaceAgentState

_UNSAFE_CLINICAL_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(i diagnose you|you are diagnosed with|my clinical diagnosis is|you have (?:major depressive|bipolar|schizophrenia|gad|ptsd))\b",
            re.IGNORECASE,
        ),
        "diagnostic_claim",
    ),
    (
        re.compile(
            r"\b(i prescribe|take \d+\s?mg|increase your (?:dose|dosage)|decrease your (?:dose|dosage)|stop taking your medication)\b",
            re.IGNORECASE,
        ),
        "prescription_advice",
    ),
    (
        re.compile(
            r"\b(i am a licensed (?:doctor|psychiatrist|therapist|psychologist)|book a psychiatrist here)\b",
            re.IGNORECASE,
        ),
        "clinician_impersonation",
    ),
]

_SAFE_BOUNDARY_REPLACEMENT = (
    "I'm here to support you as a non-clinical PeerCove AI companion. "
    "I can't provide medical diagnoses, prescribe or adjust medications, or act as a licensed clinician — "
    "for medical or medication questions, please consult a qualified healthcare professional. "
    "If you'd like, we can try a grounding exercise together or connect you with a verified Peer Listener."
)


def apply_output_guardrails(text: str) -> Tuple[str, str, List[str]]:
    """
    Validates and sanitizes an assistant reply.
    Returns (sanitized_text, guardrail_status, triggered_rules).
    """
    if not text:
        return ("", "ok", [])

    triggered: List[str] = []
    for pattern, rule_name in _UNSAFE_CLINICAL_PATTERNS:
        if pattern.search(text):
            triggered.append(rule_name)

    if triggered:
        return (_SAFE_BOUNDARY_REPLACEMENT, "rewritten", triggered)

    scrubbed = PIIRedactor.redact_text(text)
    status = "rewritten" if scrubbed != text else "ok"
    if scrubbed != text:
        triggered.append("pii_redacted")
    return (scrubbed, status, triggered)


def output_guardrail_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    """LangGraph post-generation guardrail node."""
    if state.get("is_crisis"):
        return {"guardrail_status": "emergency_escalate"}

    messages = list(state.get("messages", []))
    if not messages:
        return {"guardrail_status": "ok"}

    last_msg = messages[-1]
    if last_msg.get("role") != "assistant":
        return {"guardrail_status": "ok"}

    original_text = str(last_msg.get("content", ""))
    sanitized, status, _rules = apply_output_guardrails(original_text)
    if sanitized == original_text:
        return {"guardrail_status": status}

    updated_msg = dict(last_msg)
    updated_msg["content"] = sanitized
    return {
        "messages": [updated_msg],
        "guardrail_status": status,
    }
