import { NextResponse } from "next/server";
import { createPeerCoveApiClient } from "@/modules/server/peercove/api-client";
import { fetchAgentTelemetry, getAgentsBaseUrl } from "@/modules/server/peercove/agent-bridge";

export const dynamic = "force-dynamic";

export async function GET() {
  const agentsBase = getAgentsBaseUrl();
  const [telemetry, mcpCatalog] = await Promise.all([
    fetchAgentTelemetry(),
    fetch(`${agentsBase}/api/v1/mcp/tools`, { signal: AbortSignal.timeout(2000) })
      .then((r) => (r.ok ? r.json() : { tools: [], count: 0 }))
      .catch(() => ({ tools: [], count: 0 })),
  ]);

  try {
    const { request } = await createPeerCoveApiClient();
    const liveData = await request<Record<string, any>>("/api/v1/orchestration/live?limit=20");
    return NextResponse.json({
      source: "postgres",
      telemetry,
      mcpTools: mcpCatalog?.tools ?? [],
      mcpToolCount: mcpCatalog?.count ?? 0,
      ...liveData,
    });
  } catch {
    return NextResponse.json({
      source: "degraded",
      telemetry,
      mcpTools: mcpCatalog?.tools ?? [],
      mcpToolCount: mcpCatalog?.count ?? 0,
      stats: {
        totalExecutions: 0,
        totalMcpCalls: 0,
        crisisTrips: telemetry.metrics?.circuitBreakerTripsTotal ?? 0,
        openSafetyCases: 0,
        suspendedSagas: telemetry.metrics?.activeSuspendedSagas ?? 0,
      },
      executions: [],
      mcpInvocations: [],
      sagas: [],
    });
  }
}
