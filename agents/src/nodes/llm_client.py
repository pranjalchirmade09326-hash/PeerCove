"""
PeerCove LLM Client Gateway.
Provides resilient chat completion across Google Gemini, OpenAI/Groq-compatible REST APIs,
and a context-aware bilingual (English / Hinglish / Hindi) conversational fallback.
Supports both legacy AIza and modern AQ-format Google AI Studio keys.
"""
import os
import re
import httpx
from pathlib import Path
from typing import List, Dict, Any
from dotenv import load_dotenv
from src.observability.metrics import TOKEN_USAGE_COUNTER

# Ensure .env is dynamically loaded from agents root
AGENTS_ROOT = Path(__file__).resolve().parent.parent.parent

# Reuse persistent HTTP/2/TLS connection pool for low-latency LLM calls
_HTTP_CLIENT = httpx.Client(timeout=12.0)


def is_configured_secret(value: str) -> bool:
    """Returns True only when an API key is non-empty and not a template placeholder."""
    cleaned = (value or "").strip()
    if not cleaned:
        return False
    lower = cleaned.lower()
    return not (
        lower.startswith("replace-with-")
        or lower.startswith("your_")
        or lower.startswith("your-")
        or "placeholder" in lower
    )


def get_api_key() -> str:
    """Reads the Gemini API key from environment or .env without clobbering valid env vars."""
    for env_name in ("GOOGLE_API_KEY", "API_KEY", "GEMINI_API_KEY"):
        candidate = (os.getenv(env_name) or "").strip()
        if is_configured_secret(candidate):
            return candidate
    load_dotenv(AGENTS_ROOT / ".env", override=False)
    for env_name in ("GOOGLE_API_KEY", "API_KEY", "GEMINI_API_KEY"):
        candidate = (os.getenv(env_name) or "").strip()
        if is_configured_secret(candidate):
            return candidate
    return ""


def _get_openai_compatible_config() -> tuple[str, str, str]:
    """Returns (base_url, api_key, model) if OPENAI_API_KEY or GROQ_API_KEY is configured."""
    load_dotenv(AGENTS_ROOT / ".env", override=False)
    openai_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if is_configured_secret(openai_key):
        return (
            os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            openai_key,
            os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        )
    groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
    if is_configured_secret(groq_key):
        return (
            "https://api.groq.com/openai/v1",
            groq_key,
            os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
        )
    return ("", "", "")


def _pick_non_repeating(candidates: List[str], prior_assistant_msgs: set[str]) -> str:
    for c in candidates:
        if c.strip() not in prior_assistant_msgs:
            return c
    return candidates[-1]


def _detect_language(text: str) -> str:
    """Detects 'hindi' (Devanagari), 'hinglish' (Romanized Hindi), or 'english'."""
    if re.search(r"[\u0900-\u097F]", text):
        return "hindi"
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    hinglish_vocab = {
        "kya", "karu", "karo", "kar", "karna", "karni", "karne", "sakte", "sakta", "sakti",
        "dimaag", "baatein", "baat", "baaat", "ho", "raha", "rahi", "rahe", "hai", "hain",
        "hoon", "hu", "mujhe", "muze", "mujhko", "mera", "meri", "mere", "aap", "tum",
        "main", "mai", "mein", "neend", "thak", "lag", "kaise", "batao", "bataiye",
        "bechaini", "ghabrahat", "ruk", "nahi", "nhi", "ek", "hindi", "kal", "aaj",
        "yaar", "bhai", "dost", "kisise", "kisi", "se", "samajh", "mann", "dil",
        "thoda", "bahut", "bohot", "kyu", "kyun", "kuch", "koi", "par", "aur",
        "padhai", "dar", "darr", "akela", "akeli", "pareshan", "udaas", "udas",
    }
    if tokens & hinglish_vocab:
        return "hinglish"
    return "english"


def invoke_gemini_chat(
    system_prompt: str,
    messages: List[Dict[str, Any]],
    temperature: float = 0.4,
    agent_name: str = "llm_gateway",
) -> str:
    """
    Executes a chat completion turn using Google Gemini, OpenAI/Groq compatible endpoints,
    or the bilingual context-aware fallback engine.
    """
    api_key = get_api_key()

    last_user_msg = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user_msg = str(m.get("content", "")).strip()
            break
    detected_lang = _detect_language(last_user_msg) if last_user_msg else "english"
    if detected_lang == "hindi":
        lang_directive = (
            "\n\nStrict Language Rule: The user is communicating in Hindi (Devanagari). "
            "Reply strictly and exclusively in Hindi (Devanagari) only — do not mix English words or switch to English, "
            "unless the user explicitly asks to switch languages."
        )
    elif detected_lang == "hinglish":
        lang_directive = (
            "\n\nStrict Language Rule: The user is communicating in Hindi/Hinglish. "
            "Reply strictly in Hindi/Hinglish only — do not switch to English, "
            "unless the user explicitly asks to switch to English."
        )
    else:
        lang_directive = (
            "\n\nStrict Language Rule: The user is communicating in English. "
            "Reply strictly and exclusively in English only — do not mix in Hindi or Hinglish words, "
            "unless the user explicitly asks to switch to another language."
        )
    effective_system_prompt = f"{system_prompt}{lang_directive}"

    # 1. Direct Google Gemini REST API
    if api_key:
        for model in ["gemini-3.1-flash-lite-preview", "gemini-3-flash-preview", "gemini-3.1-flash-lite"]:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                headers = {
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                }

                contents = []
                for m in messages:
                    role = "user" if m.get("role") == "user" else "model"
                    txt = str(m.get("content", "")).strip()
                    if txt:
                        contents.append({"role": role, "parts": [{"text": txt}]})

                if not contents or contents[-1].get("role") != "user":
                    contents.append(
                        {
                            "role": "user",
                            "parts": [{"text": "Hello, I am reaching out for supportive reflection."}],
                        }
                    )

                payload = {
                    "systemInstruction": {"parts": [{"text": effective_system_prompt}]},
                    "contents": contents,
                    "generationConfig": {"temperature": temperature, "maxOutputTokens": 1024},
                }

                res = _HTTP_CLIENT.post(url, headers=headers, json=payload)

                if res.status_code == 200:
                    data = res.json()
                    usage = data.get("usageMetadata", {})
                    prompt_tokens = int(usage.get("promptTokenCount", 0) or 0)
                    completion_tokens = int(usage.get("candidatesTokenCount", 0) or 0)
                    if prompt_tokens > 0:
                        TOKEN_USAGE_COUNTER.labels(
                            agent_name=agent_name, token_type="prompt"
                        ).inc(prompt_tokens)
                    if completion_tokens > 0:
                        TOKEN_USAGE_COUNTER.labels(
                            agent_name=agent_name, token_type="completion"
                        ).inc(completion_tokens)
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        if parts:
                            return parts[0].get("text", "").strip()
                else:
                    print(f"[llm_client] Direct REST {model} returned {res.status_code}: {res.text[:200]}")
            except Exception as e:
                print(f"[llm_client] Direct REST invocation error with {model}: {e}")

    # 2. Optional OpenAI / Groq Compatible Fallback
    oai_base, oai_key, oai_model = _get_openai_compatible_config()
    if oai_key:
        try:
            oai_messages = [{"role": "system", "content": effective_system_prompt}]
            for m in messages:
                role = "user" if m.get("role") == "user" else "assistant"
                txt = str(m.get("content", "")).strip()
                if txt:
                    oai_messages.append({"role": role, "content": txt})
            with httpx.Client(timeout=20.0) as client:
                res = client.post(
                    f"{oai_base}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {oai_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": oai_model,
                        "messages": oai_messages,
                        "temperature": temperature,
                        "max_tokens": 600,
                    },
                )
                if res.status_code == 200:
                    data = res.json()
                    usage = data.get("usage", {})
                    if usage.get("prompt_tokens"):
                        TOKEN_USAGE_COUNTER.labels(
                            agent_name=agent_name, token_type="prompt"
                        ).inc(int(usage["prompt_tokens"]))
                    if usage.get("completion_tokens"):
                        TOKEN_USAGE_COUNTER.labels(
                            agent_name=agent_name, token_type="completion"
                        ).inc(int(usage["completion_tokens"]))
                    choices = data.get("choices", [])
                    if choices:
                        content = choices[0].get("message", {}).get("content", "").strip()
                        if content:
                            return content
        except Exception as e:
            print(f"[llm_client] OpenAI-compatible invocation error: {e}")

    # 3. Context-Aware Bilingual Resilient Fallback (Hindi / Hinglish / English)
    last_user_msg = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user_msg = str(m.get("content", "")).strip()
            break

    lower_msg = last_user_msg.lower()
    prior_assistant_msgs = {
        str(m.get("content", "")).strip()
        for m in messages
        if m.get("role") == "assistant"
    }
    lang = _detect_language(last_user_msg)
    is_hinglish = lang in ("hinglish", "hindi")

    # A. Language capability / "can you speak in Hindi/English?"
    if any(k in lower_msg for k in ["hindi", "hinglish", "english", "language", "bhasha", "हिंदी"]) and any(
        k in lower_msg for k in ["baat", "baaat", "speak", "talk", "bol", "kar sakte", "samajh", "सकते", "कर"]
    ):
        if lang == "hindi" or "हिंदी" in lower_msg:
            return (
                "हाँ बिल्कुल! हम हिंदी में आराम से बात कर सकते हैं। "
                "मैं यहाँ आपकी बात पूरे ध्यान से सुनने के लिए हूँ — बताइए, आज आपके मन में क्या चल रहा है?"
            )
        if is_hinglish or "hindi" in lower_msg or "hinglish" in lower_msg:
            return (
                "Haan bilkul! Hum Hindi mein aaram se baat kar sakte hain. "
                "Aap jis tarah comfortable feel karein waise share karein — aaj aapke mann mein kya chal raha hai?"
            )
        return (
            "Of course! We can talk comfortably in English. "
            "I'm here to listen with my full attention — what's on your mind today?"
        )

    # B. Exam / Study / Interview / Career / Work Stress
    if any(
        k in lower_msg
        for k in [
            "exam", "test", "paper", "padhai", "study", "syllabus", "marks", "result",
            "interview", "job", "career", "work", "office", "deadline", "college",
        ]
    ):
        if is_hinglish:
            return _pick_non_repeating(
                [
                    (
                        "Kal exam hai to thoda nervous ya pressured feel hona bilkul natural hai. "
                        "Abhi dimaag ko overload karne ke bajay ek chota reset lete hain:\n\n"
                        "1. **60-Second Calm Breath**: 4 second naak se saans lein, 4 second rokein, aur 6 second dheere-dheere bahar chhodein — isse exam ki ghabrahat kam hoti hai.\n"
                        "2. **Sirf 1 Key Topic**: Poora syllabus ek sath sochne ke bajay bas 1–2 sabse important topics revise karein.\n"
                        "3. **Neend aur Paani**: Thoda paani piyein aur mind ko rest zaroor dein taaki kal recall sharp rahe.\n\n"
                        "Kaunsa subject hai kal aur kis cheez ki sabse zyada tension ho rahi hai?"
                    ),
                    (
                        "Main samajh sakta hoon ki exam ya kaam ka pressure kitna heavy lag sakta hai. "
                        "Aapne jitni taiyari ki hai uspe bharosa rakhein — ek topic pe focus karein aur beech mein 2 minute ki gehri saans lein. "
                        "Kya aap kisi topic ya tension ke baare mein share karna chahenge?"
                    ),
                ],
                prior_assistant_msgs,
            )
        return _pick_non_repeating(
            [
                (
                    "Having an upcoming exam or deadline can bring a lot of pressure, and feeling nervous is completely natural.\n\n"
                    "Let's take the edge off so your mind can focus clearly:\n"
                    "1. **Reset your breathing**: Inhale for 4s, exhale slowly for 6s to settle pre-exam jitters.\n"
                    "2. **Shrink the scope**: Pick just 1–2 core topics instead of trying to hold the entire syllabus in your head at once.\n"
                    "3. **Protect rest**: Even short sleep helps memory recall far better than late-night panic.\n\n"
                    "Which subject or part of tomorrow's exam is weighing on you most?"
                ),
            ],
            prior_assistant_msgs,
        )

    # C. Loneliness / Wanting to talk to someone ("kisise baat karni hai", "lonely")
    if any(
        k in lower_msg
        for k in [
            "kisise baat", "kisi se baat", "akela", "akeli", "lonely", "alone",
            "talk to someone", "listen to me", "koi nahi", "peer", "listener",
        ]
    ):
        if is_hinglish:
            return _pick_non_repeating(
                [
                    (
                        "Main samajh sakta hoon — kabhi-kabhi bas kisi se dil ki baat share karne ki zaroorat mehsoos hoti hai. "
                        "Aap abhi mujhse bina kisi hesitation ke sab kuch share kar sakte hain, aur agar aap kisi **real Peer Listener** se 1-on-1 baat karna chahein to upar **Schedule Session** button se turant call/chat connect kar sakte hain.\n\n"
                        "Bataiye, aaj aap kaisi baat par halka feel karna chahte hain?"
                    ),
                ],
                prior_assistant_msgs,
            )
        return (
            "Sometimes you just need someone who will truly listen without judgment. "
            "You can share whatever is on your mind right here with me, or click **Schedule Session** above to connect 1-on-1 with a verified Peer Listener. "
            "What feels heaviest for you right now?"
        )

    # D. Overthinking / Past memories / Racing mind
    if any(k in lower_msg for k in ["overthinking", "purani", "baatein", "thoughts", "racing", "mind", "soch"]):
        if is_hinglish:
            return (
                "Main samajh sakta hoon ki jab ek hi baat dimaag mein baar-baar ghoomti hai, to kitni thakan aur bechaini hoti hai.\n\n"
                "Abhi ye 3 chote steps try karein:\n"
                "1. **Thought ko label karein**: Khud se kahein — *'Ye sirf ek thought hai, abhi ki reality nahi.'*\n"
                "2. **5-4-3-2-1 Grounding**: Apne aas-paas ki 3 cheezein dekhein aur 2 aawazein sunein.\n"
                "3. **Long Exhale**: Saans andar lene se double time mein dheere bahar chhodein.\n\n"
                "Kis baat ko lekar sabse zyada overthinking ho rahi hai?"
            )
        return (
            "I hear how exhausting it is when your mind keeps looping over the same thoughts.\n\n"
            "Try a gentle reset right now:\n"
            "1. **Name the thought**: Remind yourself, *'This is a thought visiting my mind, not an emergency happening now.'*\n"
            "2. **Ground into your senses**: Feel your feet on the floor and relax your shoulders.\n"
            "3. **Long exhale**: Breathe out slower than you breathe in.\n\n"
            "What thought is looping the most for you?"
        )

    # E. Somatic Breathwork / Anxiety / Panic
    if any(k in lower_msg for k in ["breath", "4-7-8", "calm", "anxious", "panic", "ghabrahat", "bechaini", "darr", "dar", "nervous", "tension", "stress"]):
        if is_hinglish:
            return (
                "Main aapke sath hoon. Aaiye milkar ek calming **4-7-8 breathing exercise** karte hain:\n\n"
                "1. **Inhale**: Naak se aaram se **4 seconds** tak saans andar lein.\n"
                "2. **Hold**: Shanti se **7 seconds** tak saans rokein.\n"
                "3. **Exhale**: Munh se dheere-dheere **8 seconds** tak saans bahar chhodein.\n\n"
                "Apne shoulders ko bilkul dheela chhod dein. Ab thoda behtar lag raha hai?"
            )
        return (
            "I am right here with you. Let's do one calm **4-7-8 breath** together:\n\n"
            "1. **Inhale gently** through your nose for **4 seconds**.\n"
            "2. **Hold softly** for **7 seconds**.\n"
            "3. **Exhale slowly** through your mouth for **8 seconds**.\n\n"
            "Let your shoulders drop. How are you feeling after that breath?"
        )

    # F. Relationship / Family / Friends
    if any(k in lower_msg for k in ["family", "parents", "ghar", "breakup", "relationship", "fight", "jhagda", "friend", "dost"]):
        if is_hinglish:
            return (
                "Jab apno ya relationships ke beech tension ya hurt hota hai, to mann bohot bhaari lagta hai. "
                "Aap bina kisi filter ke bata sakte hain ki kya baat hui — main dhyan se sun raha hoon."
            )
        return (
            "Relationship and family strain can weigh heavily on your heart. "
            "Take your time and share what happened — I am listening without judgment."
        )

    # G. User Wants to Share / Talk
    if any(k in lower_msg for k in ["share", "batana", "bolna", "vent", "baat"]):
        if is_hinglish:
            return (
                "Haan bilkul! Main poora dhyan se sun raha hoon. Aaj aisa kya hua jiski wajah se aapka mann bhaari lag raha hai?\n\n"
                "Aap shuru se bataiye — main bina kisi judgment ke sirf aapki baat sunne ke liye hoon."
            )
        return (
            "I am listening with full care. Tell me what happened today — take all the space you need."
        )

    # H. Sadness / Low Energy
    if any(k in lower_msg for k in ["sad", "udas", "udaas", "rona", "bura", "low", "down", "heavy", "pareshan"]):
        if is_hinglish:
            return (
                "Udaas ya pareshan feel karna bohot exhausting ho sakta hai. "
                "Kya koi specific incident hua hai, ya bina kisi ek wajah ke mann bhaari lag raha hai? Aap aaram se bata sakte hain."
            )
        return (
            "Carrying sadness or heaviness can feel exhausting. "
            "Did something specific happen today, or did this low feeling build up over time?"
        )

    # I. Sleep / Night Restlessness
    if any(k in lower_msg for k in ["sleep", "neend", "bed", "night", "raat", "insomnia"]):
        if is_hinglish:
            return (
                "Raat ko jab neend nahi aati aur dimaag chalta rehta hai to bohot thakan hoti hai:\n"
                "• **Pressure chhodein**: Sone ki zabardasti koshish na karein, bas body ko aaram dein.\n"
                "• **4-6 Breathing**: 4 second inhale aur 6 second slow exhale karein.\n"
                "• **Mind dump**: Kal ke kaam side mein note karke dimaag halka karein.\n\n"
                "Kya aap chahte hain hum ek short relaxation guide karein?"
            )
        return (
            "When your body is tired but your mind won't switch off, try taking the pressure off forcing sleep: "
            "unclench your jaw, breathe in for 4 counts and out for 6, and let tomorrow's tasks wait until morning. "
            "Would you like a short bedtime wind-down?"
        )

    # J. Greetings
    if len(lower_msg.split()) <= 4 and any(k in lower_msg for k in ["hi", "hello", "hey", "namaste", "hii", "helo"]):
        if is_hinglish:
            return _pick_non_repeating(
                [
                    "Namaste! Main aapka PeerCove Companion hoon. Aap kaise hain aaj? Jo bhi baat share karni ho, aaram se bataiye.",
                    "Hello! Main yahan aapki baat sunne ke liye hoon. Aaj aap kaisa mehsoos kar rahe hain?",
                ],
                prior_assistant_msgs,
            )
        return _pick_non_repeating(
            [
                "Hello! I'm glad you reached out. How are you feeling today, and what's on your mind?",
                "Hi there! I'm here to listen whenever you're ready. What would you like to talk through today?",
            ],
            prior_assistant_msgs,
        )

    # K. Meta-feedback ("ek hi answer de rahe ho", "thik se answer nahi")
    if any(k in lower_msg for k in ["same", "ek hi", "repeat", "robot", "phir se", "thik se"]):
        if is_hinglish:
            return (
                "Aapki baat bilkul sahi hai — main sorry hoon agar pehle jawab helpful nahi lage. "
                "Aap mujhe seedhe bataiye ki abhi aapko kis cheez par madad chahiye (jaise exam stress, neend, grounding exercise, ya Peer Listener se connect hona)?"
            )
        return (
            "You're right to point that out, and I apologize. Tell me directly what would help most right now — "
            "stress relief, exam/work calm, journaling, or connecting with a Peer Listener?"
        )

    # L. Non-repeating conversational continuation
    if is_hinglish:
        return _pick_non_repeating(
            [
                "Main aapki baat dhyan se sun raha hoon. Is situation mein abhi sabse zyada aapko kya pareshan kar raha hai?",
                "Samajh sakta hoon — jab itni cheezein ek sath dimaag mein chalti hain to thoda halka feel karne ke liye baat karna zaroori hota hai. Aage bataiye, kya hua?",
                "Main yahan bina kisi judgment ke aapke sath hoon. Aap detail mein share kar sakte hain, ya agar chahein to hum 4-7-8 grounding ya Peer Listener session try kar sakte hain.",
            ],
            prior_assistant_msgs,
        )

    return _pick_non_repeating(
        [
            "I hear you. What part of what you're going through feels heaviest right now?",
            "Thank you for opening up. Would you like to talk through what happened, try a 4-7-8 grounding exercise, or connect with a Peer Listener?",
            "I'm right here listening without judgment — feel free to share as much detail as you'd like.",
        ],
        prior_assistant_msgs,
    )


def call_llm_with_fallback(
    system_prompt: str,
    messages: List[Dict[str, Any]],
    temperature: float = 0.4,
    agent_name: str = "llm_gateway",
) -> str:
    """Backwards-compatible alias for invoke_gemini_chat with contextual fallback."""
    return invoke_gemini_chat(
        system_prompt, messages, temperature=temperature, agent_name=agent_name
    )
