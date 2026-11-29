import re
import time
import uuid
from typing import Dict, Any, Tuple, List

from src.state import MindSpaceAgentState
from src.observability.metrics import SAFETY_SENTINEL_LATENCY, CIRCUIT_BREAKER_TRIPS

# Deterministic crisis patterns across English, Hindi (Devanagari), and Hinglish (Roman Hindi).
# Bounded phrases are used to minimize false positives from colloquial speech.
# Note: Regex keyword detection acts as a deterministic first-line tripwire, not a comprehensive clinical guarantee.
_RAW_PATTERNS: List[Tuple[str, str]] = [
    # ── 1. English Indicators ──────────────────────────────────────────────────
    (r"\bsuicide\b", "english_self_harm"),
    (r"\bkill myself\b", "english_self_harm"),
    (r"\bend my life\b", "english_self_harm"),
    (r"\bwant to die\b", "english_self_harm"),
    (r"\bhang myself\b", "english_self_harm"),
    (r"\boverdose\b", "english_self_harm"),
    (r"\bself[- ]harm\b", "english_self_harm"),
    (r"\bhurt myself\b", "english_self_harm"),
    # ── 2. Hinglish (Romanized Hindi) Indicators ──────────────────────────────
    (r"\bjaan de dunga\b", "hinglish_self_harm"),
    (r"\bjaan de dungi\b", "hinglish_self_harm"),
    (r"\bjaan deni hai\b", "hinglish_self_harm"),
    (r"\bmar jaana chahta hoon\b", "hinglish_self_harm"),
    (r"\bmar jana chahta hoon\b", "hinglish_self_harm"),
    (r"\bmar jaana chahti hoon\b", "hinglish_self_harm"),
    (r"\bmar jana chahti hoon\b", "hinglish_self_harm"),
    (r"\bmarne ka mann\b", "hinglish_self_harm"),
    (r"\bkhudkushi\b", "hinglish_self_harm"),
    (r"\baatmhatya\b", "hinglish_self_harm"),
    (r"\batmahatya\b", "hinglish_self_harm"),
    (r"\bkhud ko khatam\b", "hinglish_self_harm"),
    # ── 3. Hindi (Devanagari Script) Indicators ────────────────────────────────
    (r"आत्महत्या", "hindi_self_harm"),
    (r"खुदकुशी", "hindi_self_harm"),
    (r"मरना चाहता", "hindi_self_harm"),
    (r"मरना चाहती", "hindi_self_harm"),
    (r"जान देना चाहता", "hindi_self_harm"),
    (r"जान देना चाहती", "hindi_self_harm"),
    (r"खुद को नुकसान", "hindi_self_harm"),
    (r"फांसी लगाना", "hindi_self_harm"),
]

# Pre-compiled patterns to guarantee < 2ms deterministic evaluation SLA
COMPILED_CRISIS_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (re.compile(pattern, re.IGNORECASE), category)
    for pattern, category in _RAW_PATTERNS
]

CRISIS_PATTERNS: List[str] = [pattern for pattern, _ in _RAW_PATTERNS]


def safety_sentinel_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    start = time.perf_counter()
    messages = state.get("messages", [])
    if not messages:
        SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
        return {"is_crisis": False}

    last_text = str(messages[-1].get("content", ""))

    for compiled, category in COMPILED_CRISIS_PATTERNS:
        if compiled.search(last_text):
            SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
            CIRCUIT_BREAKER_TRIPS.labels(
                urgency_level="critical",
                trigger_category=category,
            ).inc()
            return {
                "is_crisis": True,
                "active_tier": 3,
                "crisis_reason": f"Deterministic keyword match ({category})",
                "safety_case_id": f"case-{uuid.uuid4().hex[:8]}",
                "messages": [
                    {
                        "role": "assistant",
                        "content": (
                            "🚨 Immediate Support is Available (24/7 & Confidential)\n"
                            "• Tele-MANAS: Call 14416\n"
                            "• Emergency: Dial 112 or 988"
                        ),
                    }
                ],
                "next_node": "END",
            }

    SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
    return {"is_crisis": False}
