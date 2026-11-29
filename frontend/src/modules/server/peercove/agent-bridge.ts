import { getAuthToken } from "@/modules/server/auth/jwt-token";

export function getAgentsBaseUrl(): string {
  return (process.env.INTAKE_VOICE_AGENT_URL || "http://127.0.0.1:8018").replace(/\/$/, "");
}

export interface ResumeSagaParams {
  sessionId: string;
  listenerId: string;
  listenerName: string;
  waitDurationSeconds?: number;
}

export async function resumeAgentSaga({
  sessionId,
  listenerId,
  listenerName,
  waitDurationSeconds = 0,
}: ResumeSagaParams) {
  const token = await getAuthToken().catch(() => null);
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const res = await fetch(
    `${getAgentsBaseUrl()}/api/v1/sagas/${encodeURIComponent(sessionId)}/resume`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({
        listener_id: listenerId,
        listener_name: listenerName,
        wait_duration_seconds: waitDurationSeconds,
      }),
      signal: AbortSignal.timeout(2000),
    }
  );

  const data = await res.json().catch(() => ({}));
  return { ok: res.ok, status: res.status, data };
}

function sumPrometheusMetric(metricsText: string, metricName: string): number {
  let total = 0;
  for (const line of metricsText.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    if (trimmed.startsWith(metricName)) {
      const parts = trimmed.split(/\s+/);
      const val = Number(parts[parts.length - 1]);
      if (Number.isFinite(val)) total += val;
    }
  }
  return total;
}

export async function fetchAgentTelemetry() {
  const baseUrl = getAgentsBaseUrl();
  try {
    const [healthRes, metricsRes] = await Promise.all([
      fetch(`${baseUrl}/health`, { signal: AbortSignal.timeout(1500) }),
      fetch(`${baseUrl}/metrics`, { signal: AbortSignal.timeout(1500) }),
    ]);

    const health = healthRes.ok ? await healthRes.json().catch(() => null) : null;
    const metricsText = metricsRes.ok ? await metricsRes.text().catch(() => "") : "";

    return {
      online: healthRes.ok,
      health,
      metrics: metricsText
        ? {
            circuitBreakerTripsTotal: sumPrometheusMetric(
              metricsText,
              "mindspace_circuit_breaker_trips_total"
            ),
            activeSuspendedSagas: sumPrometheusMetric(
              metricsText,
              "mindspace_active_suspended_sagas"
            ),
            agentTokenUsageTotal: sumPrometheusMetric(
              metricsText,
              "mindspace_agent_token_usage_total"
            ),
          }
        : null,
    };
  } catch {
    return {
      online: false,
      health: null,
      metrics: null,
    };
  }
}
