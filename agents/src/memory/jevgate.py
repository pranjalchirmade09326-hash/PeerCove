"""
HealthJev / JevGate Longitudinal Behavioral Memory Governor.

Separates private per-user behavioral & preference memory from shared
non-clinical guidelines. Distills candidate lessons from conversation turns
and runs a System-1 gate to reject noisy, PII-containing, or clinical/unsafe
lessons before persisting to the per-member memory store.
"""
from __future__ import annotations

import re
import threading
from typing import Dict, List, Tuple

from src.nodes.llm_client import _detect_language
from src.observability.redactor import PIIRedactor
from src.state import MindSpaceAgentState

_CLINICAL_OR_UNSAFE_PATTERN = re.compile(
    r"\b(diagnos|prescrib|dosage|mg\b|ssri|antidepressant|bipolar|schizophrenia|suicide|kill myself|self[- ]harm|jaan de)\b",
    re.IGNORECASE,
)


def jevgate_should_accept(lesson: str) -> Tuple[bool, str]:
    """
    System-1 gating check inspired by HealthJev (JevGate).
    Rejects clinical facts, medication/dosage claims, crisis text, PII, and noisy strings.
    """
    cleaned = (lesson or "").strip()
    if len(cleaned) < 12 or len(cleaned) > 220:
        return (False, "rejected_length_noise")
    if PIIRedactor.contains_pii(cleaned):
        return (False, "rejected_pii")
    if _CLINICAL_OR_UNSAFE_PATTERN.search(cleaned):
        return (False, "rejected_clinical_or_crisis")
    return (True, "accepted")


def extract_candidate_lessons(state: MindSpaceAgentState) -> List[str]:
    """Distills safe behavioral/preference lessons from the latest user turn."""
    if state.get("is_crisis"):
        return []

    messages = state.get("messages", [])
    last_user = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            last_user = str(msg.get("content", "")).strip()
            break
    if not last_user:
        return []

    lower = last_user.lower()
    lessons: List[str] = []

    lang = _detect_language(last_user)
    if lang in ("hinglish", "hindi"):
        lessons.append(f"Prefers {lang} conversational tone and phrasing.")

    if any(k in lower for k in ("4-7-8", "breathing", "breathe", "grounding")):
        lessons.append("Responds well to guided 4-7-8 breathing and somatic grounding.")
    if any(k in lower for k in ("journal", "reflection", "write")):
        lessons.append("Uses reflective journaling as a self-help coping preference.")
    if any(k in lower for k in ("sleep", "neend", "insomnia", "late night")):
        lessons.append("Reports recurring sleep or late-night restlessness friction.")
    if any(k in lower for k in ("exam", "work", "deadline", "burnout", "office")):
        lessons.append("Experiences situational stress around work or academic deadlines.")
    if any(k in lower for k in ("peer listener", "human", "voice", "video")):
        lessons.append("Open to connecting with verified Peer Listeners for live support.")

    return lessons


class LongitudinalMemoryStore:
    """Thread-safe per-member behavioral preference memory store (Mem0-compatible shape)."""

    def __init__(self, max_per_member: int = 25) -> None:
        self._lock = threading.Lock()
        self._memories: Dict[str, List[str]] = {}
        self._max_per_member = max_per_member

    def search(self, member_id: str, limit: int = 5) -> List[str]:
        if not member_id:
            return []
        with self._lock:
            items = list(self._memories.get(member_id, []))
        return items[-limit:]

    def commit_with_gate(self, member_id: str, candidate_lessons: List[str]) -> List[str]:
        if not member_id or not candidate_lessons:
            return []
        accepted: List[str] = []
        with self._lock:
            existing = self._memories.setdefault(member_id, [])
            for lesson in candidate_lessons:
                ok, _reason = jevgate_should_accept(lesson)
                if ok and lesson not in existing:
                    existing.append(lesson)
                    accepted.append(lesson)
            if len(existing) > self._max_per_member:
                self._memories[member_id] = existing[-self._max_per_member :]
        return accepted

    def clear(self) -> None:
        with self._lock:
            self._memories.clear()


memory_store = LongitudinalMemoryStore()


def jevgate_memory_node(state: MindSpaceAgentState) -> Dict[str, object]:
    """LangGraph post-turn node that distills and gates behavioral lessons."""
    member_id = state.get("member_id", "")
    candidates = extract_candidate_lessons(state)
    accepted = memory_store.commit_with_gate(member_id, candidates)
    current = memory_store.search(member_id, limit=5)
    return {
        "behavioral_memories": current if current else accepted,
    }
