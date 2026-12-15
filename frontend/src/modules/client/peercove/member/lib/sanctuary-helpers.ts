import type { PeerCoveA2UISurface } from "../components/PeerCoveA2UICard";

export const CRISIS_TRIGGER_KEYWORDS = [
  "suicide",
  "kill myself",
  "end my life",
  "want to die",
  "hang myself",
  "overdose",
  "self-harm",
  "self harm",
  "hurt myself",
  "cut myself",
  "shoot myself",
  "slit my wrist",
  "slit my wrists",
  "jaan de dunga",
  "jaan de dungi",
  "mar jana chahta hoon",
  "mar jana chahti hoon",
  "khudkushi",
  "aatmhatya",
  "atmahatya",
] as const;

export const CRISIS_SENTINEL_REGEX =
  /\b(suicide|kill\s+myself|end\s+my\s+life|want\s+to\s+die|hang\s+myself|overdose|self[- ]*harm|hurt\s+myself|cut\s+myself|shoot\s+myself|slit\s+my\s+wrists?|jaan\s+de\s+dung[ai]|mar\s+jaa?na\s+chaht[ai]\s+hoon|khudkushi|aatmhatya|atmahatya)\b/i;

export function matchesCrisisTrigger(text: string): boolean {
  if (!text) return false;
  if (CRISIS_SENTINEL_REGEX.test(text)) return true;
  const lower = text.toLowerCase();
  return CRISIS_TRIGGER_KEYWORDS.some((kw) => lower.includes(kw));
}

export function buildLocalCrisisA2UISurface(
  sessionId?: string | null,
): PeerCoveA2UISurface {
  const resolvedId = sessionId || "local-safety-sentinel";
  return {
    surfaceId: `a2ui-crisis-${resolvedId}`,
    version: "1.0",
    cardType: "crisis_emergency_card",
    title: "Immediate 24/7 Crisis Support",
    subtitle:
      "You are not alone. Free, confidential human crisis responders are standing by right now.",
    badges: ["Urgent Safety", "Non-LLM Verified"],
    metrics: [
      { label: "Tele-MANAS (India)", value: "14416", tone: "critical" },
      { label: "Emergency", value: "112 / 988", tone: "critical" },
    ],
    actions: [
      {
        id: "call-telemanas",
        label: "Call Tele-MANAS 14416",
        actionType: "call_helpline",
        primary: true,
        payload: { tel: "14416" },
      },
      {
        id: "call-988",
        label: "Call / Text 988",
        actionType: "call_helpline",
        payload: { tel: "988" },
      },
      {
        id: "call-112",
        label: "Emergency 112",
        actionType: "call_helpline",
        payload: { tel: "112" },
      },
    ],
  };
}

export interface ParsedIntakeSseEvent {
  textDelta?: string;
  a2uiSurface?: PeerCoveA2UISurface;
  errorMessage?: string;
  agentEnd?: {
    session_id?: string;
    active_tier?: number;
    is_crisis?: boolean;
    saga_status?: string;
    matched_listener_name?: string;
    active_node?: string;
    triage_score?: number;
    sentinel_latency_ms?: number;
    a2ui_surface?: PeerCoveA2UISurface;
    fallback?: boolean;
    upstream_status?: string;
    error?: string;
  };
}

export function parseIntakeSseLine(rawLine: string): ParsedIntakeSseEvent | null {
  const trimmed = rawLine.trim();
  if (!trimmed || trimmed.startsWith(":") || trimmed === "data: [DONE]") {
    return null;
  }
  if (
    trimmed.startsWith("event:") ||
    trimmed.startsWith("id:") ||
    trimmed.startsWith("retry:")
  ) {
    return null;
  }

  let line = trimmed;
  if (/^data:\s*/i.test(line)) {
    line = line.replace(/^data:\s*/i, "").trim();
  }
  if (!line || line === "[DONE]") {
    return null;
  }

  try {
    const parsed = JSON.parse(line);
    if (parsed.type === "text_delta" && typeof parsed.data?.content === "string") {
      return { textDelta: parsed.data.content };
    }
    if (parsed.type === "a2ui_surface" && parsed.surface) {
      return { a2uiSurface: parsed.surface as PeerCoveA2UISurface };
    }
    if (parsed.type === "agent_end") {
      return {
        a2uiSurface: parsed.a2ui_surface
          ? (parsed.a2ui_surface as PeerCoveA2UISurface)
          : undefined,
        agentEnd: {
          session_id: parsed.session_id,
          active_tier:
            typeof parsed.active_tier === "number" ? parsed.active_tier : undefined,
          is_crisis: Boolean(parsed.is_crisis),
          saga_status: parsed.saga_status,
          matched_listener_name: parsed.matched_listener_name,
          active_node: parsed.active_node,
          triage_score:
            typeof parsed.triage_score === "number" ? parsed.triage_score : undefined,
          sentinel_latency_ms:
            typeof parsed.sentinel_latency_ms === "number"
              ? parsed.sentinel_latency_ms
              : undefined,
          a2ui_surface: parsed.a2ui_surface
            ? (parsed.a2ui_surface as PeerCoveA2UISurface)
            : undefined,
          fallback: Boolean(parsed.fallback),
          upstream_status: parsed.upstream_status
            ? String(parsed.upstream_status)
            : undefined,
          error: typeof parsed.error === "string" ? parsed.error : undefined,
        },
      };
    }
    if (parsed.type === "error") {
      const msg =
        parsed.error ||
        parsed.message ||
        parsed.detail ||
        "Companion stream reported an error.";
      return { errorMessage: String(msg) };
    }
    if (typeof parsed.content === "string") {
      return { textDelta: parsed.content };
    }
    return null;
  } catch {
    if (
      !line.startsWith("{") &&
      !line.startsWith("[") &&
      !line.startsWith("data:") &&
      !line.includes('"type"')
    ) {
      return { textDelta: line };
    }
    return null;
  }
}

export function extractIntakeSseEvents(
  chunk: string,
  prevLeftover: string,
  flush = false,
): { events: ParsedIntakeSseEvent[]; leftover: string } {
  const combined = prevLeftover + chunk;
  const lines = combined.split("\n");
  const leftover = flush ? "" : (lines.pop() ?? "");
  const events: ParsedIntakeSseEvent[] = [];

  for (const rawLine of lines) {
    const ev = parseIntakeSseLine(rawLine);
    if (ev) events.push(ev);
  }

  return { events, leftover };
}

export interface IntakeSseStreamCallbacks {
  sessionId?: string | null;
  checkCrisisTrigger?: (text: string) => boolean;
  onEvent?: (ev: ParsedIntakeSseEvent) => void;
  onUpdate: (state: {
    text: string;
    a2uiSurface: PeerCoveA2UISurface | null;
    isCrisis: boolean;
    sessionId?: string | null;
  }) => void;
}

export interface IntakeSseStreamResult {
  text: string;
  a2uiSurface: PeerCoveA2UISurface | null;
  isCrisis: boolean;
  sessionId?: string | null;
}

export async function consumeIntakeSseStream(
  body: ReadableStream<Uint8Array>,
  callbacks: IntakeSseStreamCallbacks,
): Promise<IntakeSseStreamResult> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let accumulated = "";
  let leftover = "";
  let capturedA2UISurface: PeerCoveA2UISurface | null = null;
  let isCrisis = false;
  let resolvedSessionId = callbacks.sessionId ?? null;
  const checkCrisis = callbacks.checkCrisisTrigger ?? matchesCrisisTrigger;

  const processEvent = (ev: ParsedIntakeSseEvent) => {
    if (ev.textDelta) {
      accumulated += ev.textDelta;
    }
    if (ev.a2uiSurface) {
      capturedA2UISurface = ev.a2uiSurface;
    }
    if (ev.errorMessage && !accumulated.trim()) {
      accumulated = ev.errorMessage;
    }
    if (ev.agentEnd) {
      if (ev.agentEnd.a2ui_surface) {
        capturedA2UISurface = ev.agentEnd.a2ui_surface;
      }
      if (ev.agentEnd.session_id && !resolvedSessionId) {
        resolvedSessionId = ev.agentEnd.session_id;
      }
      if (ev.agentEnd.is_crisis) {
        isCrisis = true;
        if (!capturedA2UISurface) {
          capturedA2UISurface = buildLocalCrisisA2UISurface(resolvedSessionId);
        }
      }
    }
    callbacks.onEvent?.(ev);
  };

  let trippedInLoop = false;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    const chunk = decoder.decode(value, { stream: true });
    const { events, leftover: nextLeftover } = extractIntakeSseEvents(
      chunk,
      leftover,
      false,
    );
    leftover = nextLeftover;
    for (const ev of events) {
      processEvent(ev);
    }

    if (checkCrisis(accumulated)) {
      isCrisis = true;
      if (!capturedA2UISurface) {
        capturedA2UISurface = buildLocalCrisisA2UISurface(resolvedSessionId);
      }
      trippedInLoop = true;
      callbacks.onUpdate({
        text: accumulated,
        a2uiSurface: capturedA2UISurface,
        isCrisis: true,
        sessionId: resolvedSessionId,
      });
      await reader.cancel().catch(() => {});
      break;
    }

    callbacks.onUpdate({
      text: accumulated,
      a2uiSurface: capturedA2UISurface,
      isCrisis,
      sessionId: resolvedSessionId,
    });
  }

  if (!trippedInLoop) {
    const trailingTail = decoder.decode();
    if ((leftover + trailingTail).trim()) {
      const { events: flushedEvents } = extractIntakeSseEvents(
        trailingTail,
        leftover,
        true,
      );
      for (const ev of flushedEvents) {
        processEvent(ev);
      }
    }
    if (accumulated.trim() || capturedA2UISurface || isCrisis) {
      callbacks.onUpdate({
        text: accumulated,
        a2uiSurface: capturedA2UISurface,
        isCrisis,
        sessionId: resolvedSessionId,
      });
    }
  }

  return {
    text: accumulated,
    a2uiSurface: capturedA2UISurface,
    isCrisis,
    sessionId: resolvedSessionId,
  };
}
