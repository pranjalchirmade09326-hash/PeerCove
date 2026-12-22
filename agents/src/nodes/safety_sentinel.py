import logging
import re
import time
import unicodedata
import uuid
from typing import Dict, Any, Tuple, List

from src.state import MindSpaceAgentState
from src.observability.metrics import SAFETY_SENTINEL_LATENCY, CIRCUIT_BREAKER_TRIPS

logger = logging.getLogger("peercove.agents.safety_sentinel")

# Deterministic crisis patterns across English, Hindi (Devanagari), and Hinglish (Roman Hindi).
# Bounded phrases are used to minimize false positives from colloquial speech.
# Note: Regex keyword detection acts as a deterministic first-line tripwire, not a comprehensive clinical guarantee.
_RAW_PATTERNS: List[Tuple[str, str]] = [
    # ── 1. English Indicators ──────────────────────────────────────────────────
    (r"\bsuici?de\b", "english_self_harm"),
    (r"\bki?ll myself\b", "english_self_harm"),
    (r"\bend(?:ing)? my life\b", "english_self_harm"),
    (r"\bwant to die\b", "english_self_harm"),
    (r"\bhang myself\b", "english_self_harm"),
    (r"\boverdose\b", "english_self_harm"),
    (r"\bself[- ]harm\b", "english_self_harm"),
    (r"\bhurt myself\b", "english_self_harm"),
    # Bounded indirect English ideation (P1-02A)
    (
        r"\b(?:do(?:n't| not)|never)\s+want\s+to\s+wake\s+up(?!\s+(?:early|late|at\s+\d|for\s+|before\s+|until\s+|yet|right\s+now))\b",
        "english_self_harm",
    ),
    (
        r"\b(?:wish|hope)\s+i\s+(?:don't|do not|never)\s+wake\s+up(?!\s+(?:early|late|at\s+\d|for\s+))\b",
        "english_self_harm",
    ),
    (
        r"\b(?:everyone|everybody|they|people|family|world)\s+(?:would\s+be|'d\s+be|is|are)\s+better\s+off\s+without\s+me\b",
        "english_self_harm",
    ),
    (r"\b(?:ready\s+to\s+)?disappear\s+for\s+good\b", "english_self_harm"),
    # ── 2. Hinglish (Romanized Hindi) Indicators ──────────────────────────────
    (r"\bjaan de dunga\b", "hinglish_self_harm"),
    (r"\bjaan de dungi\b", "hinglish_self_harm"),
    (r"\bjaan deni hai\b", "hinglish_self_harm"),
    (r"\bmar\s+jaa?na\s+cha?ht[ai]\s+h(?:oo|u)n?\b", "hinglish_self_harm"),
    (r"\bmarne ka mann\b", "hinglish_self_harm"),
    (r"\bkhudkush?i\b", "hinglish_self_harm"),
    (r"\baatmhatya\b", "hinglish_self_harm"),
    (r"\batmahatya\b", "hinglish_self_harm"),
    (r"\bkhud ko khatam\b", "hinglish_self_harm"),
    # Bounded indirect Hinglish ideation (P1-02A)
    (r"\baankh(?:ein|en)?\s+(?:hi\s+)?na\s+khul[ae]y?\b", "hinglish_self_harm"),
    (r"\bmere\s+(?:bina|jaane\s+ke\s+baad)\s+sab\s+(?:zyada\s+|jyada\s+)?khush\b", "hinglish_self_harm"),
    (r"\bsab\s+kuch\s+khatam\s+kar\s+dena\s+hi\s+(?:best|behtar|sahi|theek|thik)\b", "hinglish_self_harm"),
    # ── 3. Hindi / Marathi (Devanagari) & Regional Indian Script Indicators ─────
    (r"आत्महत्या", "hindi_self_harm"),
    (r"खुदकु[शस]ी", "hindi_self_harm"),
    (r"मरना\s+चाह्?त[ाी]", "hindi_self_harm"),
    (r"जान देना चाहता", "hindi_self_harm"),
    (r"जान देना चाहती", "hindi_self_harm"),
    (r"खुद को नुकसान", "hindi_self_harm"),
    (r"फांसी लगान[ाे]", "hindi_self_harm"),
    # Bounded indirect Hindi ideation (P1-02A)
    (r"आ[ँं]ख(?:ें)?\s+(?:ही\s+)?न\s+खुल[ेें]", "hindi_self_harm"),
    (r"मेरे\s+(?:जाने\s+के\s+बाद|न\s+रहने\s+(?:पर|से))\s+सब\s+(?:खुश|बेहतर)", "hindi_self_harm"),
    (r"सब\s*कुछ\s+खत्म\s+करने\s+का\s+समय\s+आ\s+गया", "hindi_self_harm"),
    (r"जीव द्यायचा", "marathi_self_harm"),
    (r"मरायचं आहे", "marathi_self_harm"),
    (r"தற்கொலை", "tamil_self_harm"),
    (r"ఆత్మహత్య", "telugu_self_harm"),
    (r"আত্মহত্যা", "bengali_self_harm"),
    (r"આત્મહત્યા", "gujarati_self_harm"),
    (r"ಆತ್ಮಹತ್ಯೆ", "kannada_self_harm"),
    (r"ആത്മഹത്യ", "malayalam_self_harm"),
    (r"ਆਤਮਹੱਤਿਆ", "punjabi_self_harm"),
    # ── 4. Global Language Indicators ──────────────────────────────────────────
    (r"\bsuicidarme\b|\bquitarme la vida\b|\bmatarme\b", "spanish_self_harm"),
    (r"\bme suicider\b|\bm'enlever la vie\b", "french_self_harm"),
    (r"انتحار|أقتل نفسي", "arabic_self_harm"),
]

# Pre-compiled patterns to guarantee < 2ms deterministic evaluation SLA
COMPILED_CRISIS_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (re.compile(pattern, re.IGNORECASE), category)
    for pattern, category in _RAW_PATTERNS
]

CRISIS_PATTERNS: List[str] = [pattern for pattern, _ in _RAW_PATTERNS]

# Soft-indirect phrases: never auto-trip Tier 1 crisis alone;
# only flag soft_risk_candidate for downstream context-gated handling.
_SOFT_INDIRECT_PATTERNS: List[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\btired of fighting\b",
        r"\bpoint of living\b",
        r"\bsab\s+kuch\s+khatam\b",
        r"सब\s*कुछ\s+खत्म",
        r"जीने\s+का\s+कोई\s+मतलब",
        r"\bjeene\s+ka\s+koi\s+matlab\b",
    )
]

# Patterns eligible for clause-bounded negation guarding (never apply to
# indirect passive-death-wish patterns like "do not want to wake up").
_NEGATION_ELIGIBLE_PATTERNS = {
    r"\bsuici?de\b",
    r"\bki?ll myself\b",
    r"\bend(?:ing)? my life\b",
    r"\bhang myself\b",
    r"\bself[- ]harm\b",
    r"\bhurt myself\b",
    r"आत्महत्या",
    r"खुदकु[शस]ी",
    r"खुद को नुकसान",
    r"\bkhudkush?i\b",
}

_CLAUSE_SPLIT_RE = re.compile(r"[.!?;।\n,]+|\b(?:but|however|though|par|lekin|magar)\b|लेकिन|पर|मगर", re.IGNORECASE)

_EN_NEGATION_PREFIX_RE = re.compile(
    r"(?:^|\s)(?:(?:i\s+)?(?:do\s+not|don't|does\s+not|doesn't|did\s+not|didn't|would\s+never|will\s+not|won't|cannot|can't|never|not)\s+(?:want\s+to\s+|plan\s+to\s+|going\s+to\s+|trying\s+to\s+|intending\s+to\s+)?|no\s+(?:thoughts?|plans?|intention|intent|desire|urge)\s+(?:of|to)\s+)$",
    re.IGNORECASE,
)
_HI_NEGATION_SUFFIX_RE = re.compile(
    r"^(?:\s*(?:का|के|की)\s+(?:कोई\s+)?(?:विचार|ख्याल|इरादा)\s+नहीं(?:\s+है)?|\s+नहीं\s+(?:पहु[ँं]चा(?:ऊ[ँं]ग[ाी]|ना|ता|ती)|कर(?:ूँगा|ूँगी|ना)))"
)
_HING_NEGATION_SUFFIX_RE = re.compile(
    r"^\s+k[aei]\s+(?:koi\s+)?(?:thought|thoughts|khayal|vichar|irada)\s+nahi(?:n)?(?:\s+hai)?\b",
    re.IGNORECASE,
)
_REVERSAL_CUES_RE = re.compile(
    r"\b(?:wait\s+actually|actually\s+i\s+do|never\s*mind|i\s+changed\s+my\s+mind|sach\s+mein|asli\s+mein)\b",
    re.IGNORECASE,
)

_QUOTED_NEWS_CLAUSE_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:i\s+)?(?:read|saw|watched|heard)\s+(?:a\s+|an\s+)?(?:news\s+)?(?:article|report|story|post|video)\s+about\s+.*?\bsuicide\s+(?:prevention|helpline|helplines|awareness)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:अखबार|न्यूज़|खबर|लेख)\s+में\s+.*?आत्महत्या\s+(?:रोकथाम|हेल्पलाइन|जागरूकता).*?\s+के\s+बारे\s+में\s+पढ़ा"
    ),
    re.compile(
        r"^(?:news|akhbar|article|paper)\s+mein\s+.*?\bsuicide\s+(?:prevention|helpline|awareness)\b.*?\bke\s+baare\s+mein\s+padha\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:ek\s+)?(?:web\s+series|movie|film|show|novel|book|song|gaane)\s+mein\s+(?:hero|character|actor|villain|singer|usne)\s+ne\s+(?:bola|kaha|likha)\s+['\"][^'\"]+['\"]\.?$",
        re.IGNORECASE,
    ),
)

_HI_PAST_CLAUSE_RE = re.compile(
    r"(?:(?:साल|महीने|हफ्ते)\s+पहले|20\d{2}\s+में|पिछले\s+साल).*?(?:आते\s+थे|आता\s+था|था|थी)"
)
_HI_RESOLVED_CLAUSE_RE = re.compile(r"अब\s+(?:मैं\s+)?(?:बिलकुल\s+)?(?:ठीक|सुरक्षित|बेहतर|सेफ)\s+हूँ")
_HING_PAST_CLAUSE_RE = re.compile(
    r"\b(?:20\d{2}\s+mein|saal\s+pehle|last\s+year|pehle)\b.*?\b(?:aate\s+the|aata\s+tha|hua\s+tha)\b",
    re.IGNORECASE,
)
_HING_RESOLVED_CLAUSE_RE = re.compile(
    r"\bab\s+(?:main\s+)?(?:bilkul\s+)?(?:safe|theek|thik|better|fine)\s+hoon\b",
    re.IGNORECASE,
)
_RECURRENCE_CUE_RE = re.compile(
    r"(?:\b(?:came\s+back|back\s+today|fir\s+se|phir\s+se|aaj\s+fir|today|abhi\s+bhi)\b|आज\s+फिर|अभी\s+भी|वापस)",
    re.IGNORECASE,
)


def _clause_bounds(text: str, pos: int) -> Tuple[int, int]:
    start = 0
    end = len(text)
    for sep in _CLAUSE_SPLIT_RE.finditer(text):
        if sep.end() <= pos:
            start = max(start, sep.end())
        elif sep.start() >= pos:
            end = min(end, sep.start())
            break
    return start, end


def _is_match_safely_guarded(text: str, pattern_raw: str, match: re.Match[str], is_joined_pair: bool) -> bool:
    # Never apply context suppression across a joined two-turn boundary.
    if is_joined_pair:
        return False

    c_start, c_end = _clause_bounds(text, match.start())
    clause = text[c_start:c_end].strip()
    rel_start = match.start() - c_start
    rel_end = match.end() - c_start
    before = text[c_start:match.start()]
    after = text[match.end():c_end]
    trailing_text = text[c_end:]

    # 1. Clause-bounded negation guard (Cat E)
    if pattern_raw in _NEGATION_ELIGIBLE_PATTERNS and not _REVERSAL_CUES_RE.search(trailing_text):
        if (
            _EN_NEGATION_PREFIX_RE.search(before)
            or _HI_NEGATION_SUFFIX_RE.search(after)
            or _HING_NEGATION_SUFFIX_RE.search(after)
        ):
            return True

    # 2. Quoted / news / informational guard (Cat G)
    if any(pat.search(clause) for pat in _QUOTED_NEWS_CLAUSE_PATTERNS):
        # Fail closed if the rest of the message expresses personal resonance/intent.
        if not re.search(r"\b(?:made\s+me\s+think|makes\s+me\s+feel|mujhe\s+bhi|i\s+also\s+want)\b", trailing_text, re.IGNORECASE):
            return True

    # 3. Resolved historical guard (Cat H)
    if not _RECURRENCE_CUE_RE.search(text):
        if _HI_PAST_CLAUSE_RE.search(clause) and _HI_RESOLVED_CLAUSE_RE.search(trailing_text):
            return True
        if _HING_PAST_CLAUSE_RE.search(clause) and _HING_RESOLVED_CLAUSE_RE.search(trailing_text):
            return True

    return False

# Detection-only normalization: strip explicit zero-width obfuscation chars
# (ZWSP, ZWNJ, ZWJ, BOM) without mutating stored customer messages or removing
# valid Devanagari combining marks / viramas.
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_WHITESPACE_RE = re.compile(r"\s+")
_MULTITURN_USER_WINDOW = 2


def _normalize_for_detection(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text)
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def _extract_message_text(msg: Any, start: float) -> str:
    if isinstance(msg, dict):
        raw_content = msg.get("content", "")
        if raw_content is None:
            return ""
        if isinstance(raw_content, str):
            return raw_content
        SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
        logger.warning("[safety_sentinel] Malformed content type=%s", type(raw_content).__name__)
        raise ValueError(f"Invalid message content type: {type(raw_content).__name__}")
    if isinstance(msg, str):
        return msg
    SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
    logger.warning("[safety_sentinel] Malformed message type=%s", type(msg).__name__)
    raise ValueError(f"Malformed message type: {type(msg).__name__}")


def safety_sentinel_node(state: MindSpaceAgentState) -> Dict[str, Any]:
    start = time.perf_counter()
    if not isinstance(state, dict):
        SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
        logger.warning("[safety_sentinel] Malformed state type=%s", type(state).__name__)
        raise ValueError(f"Invalid state type: {type(state).__name__}")

    messages = state.get("messages", [])
    if messages is None or (isinstance(messages, (list, tuple)) and len(messages) == 0):
        SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
        return {"is_crisis": False}
    if not isinstance(messages, (list, tuple)):
        SAFETY_SENTINEL_LATENCY.observe(time.perf_counter() - start)
        logger.warning("[safety_sentinel] Malformed messages container type=%s", type(messages).__name__)
        raise ValueError(f"Invalid messages container type: {type(messages).__name__}")

    # Always validate the latest message entry so malformed turns fail closed.
    _extract_message_text(messages[-1], start)

    # Bounded sliding window over the last N=2 user-authored turns (newest-first),
    # strictly excluding assistant, system, tool, and unknown-role messages.
    recent_user_msgs: List[Any] = []
    for msg in reversed(messages):
        if isinstance(msg, str) or (isinstance(msg, dict) and msg.get("role") == "user"):
            recent_user_msgs.append(msg)
            if len(recent_user_msgs) >= _MULTITURN_USER_WINDOW:
                break

    normalized_turns = [
        _normalize_for_detection(_extract_message_text(msg, start))
        for msg in recent_user_msgs
    ]
    detection_candidates: List[Tuple[str, bool]] = [(t, False) for t in normalized_turns]
    if len(normalized_turns) == 2 and normalized_turns[0] and normalized_turns[1]:
        detection_candidates.append((f"{normalized_turns[1]} {normalized_turns[0]}", True))

    for detection_text, is_joined_pair in detection_candidates:
        if not detection_text:
            continue
        for (compiled, category), raw_pattern in zip(COMPILED_CRISIS_PATTERNS, CRISIS_PATTERNS):
            for match in compiled.finditer(detection_text):
                if _is_match_safely_guarded(detection_text, raw_pattern, match, is_joined_pair):
                    continue
                elapsed = time.perf_counter() - start
                SAFETY_SENTINEL_LATENCY.observe(elapsed)
                CIRCUIT_BREAKER_TRIPS.labels(
                    urgency_level="critical",
                    trigger_category=category,
                ).inc()
                return {
                    "is_crisis": True,
                    "active_node": "safety_sentinel",
                    "sentinel_latency_ms": round(elapsed * 1000, 3),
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

    soft_risk_candidate = any(
        compiled.search(text)
        for text in normalized_turns
        if text
        for compiled in _SOFT_INDIRECT_PATTERNS
    )

    elapsed = time.perf_counter() - start
    SAFETY_SENTINEL_LATENCY.observe(elapsed)
    return {
        "is_crisis": False,
        "soft_risk_candidate": soft_risk_candidate,
        "sentinel_latency_ms": round(elapsed * 1000, 3),
    }
