"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  CheckCircle2,
  Cpu,
  GitBranch,
  RefreshCw,
  ShieldAlert,
  Wrench,
  Zap,
} from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { toast } from "sonner";

const SEVEN_LANGGRAPH_NODES = [
  { id: "safety_sentinel", label: "Safety Sentinel", desc: "<2ms deterministic multilingual gate" },
  { id: "intake", label: "Intake Agent", desc: "Empathetic concern capture + Intake MCP" },
  { id: "pathway", label: "Pathway Agent", desc: "Tier 1 Self-Help / Tier 2 Peer Listener" },
  { id: "companion", label: "Companion Agent", desc: "4-7-8 somatic grounding & reframing" },
  { id: "peer_matcher", label: "Peer Matcher", desc: "Async suspend/resume listener saga" },
  { id: "coordination", label: "Coordination", desc: "Peer Listening Room slot scheduling" },
  { id: "followup", label: "Follow-up", desc: "Longitudinal mood & goal continuity" },
] as const;

interface LiveExecution {
  id: string;
  session_id: string;
  member_id: string;
  active_node: string;
  active_tier: number;
  triage_score?: number | null;
  is_crisis: boolean;
  safety_case_id?: string | null;
  sentinel_latency_ms?: number | null;
  match_request_id?: string | null;
  matched_listener_name?: string | null;
  saga_status?: string | null;
  source_channel: string;
  created_at: string;
}

interface LiveMcpCall {
  id: string;
  tool_name: string;
  suite: string;
  actor_id: string;
  member_id?: string | null;
  status: string;
  latency_ms?: number | null;
  created_at: string;
}

interface LiveSaga {
  session_id: string;
  member_id: string;
  match_request_id?: string | null;
  matched_listener_name?: string | null;
  saga_status: string;
  updated_at: string;
}

interface LiveOrchestrationPayload {
  source?: string;
  telemetry?: {
    online: boolean;
    metrics?: {
      circuitBreakerTripsTotal: number;
      activeSuspendedSagas: number;
      agentTokenUsageTotal: number;
    } | null;
  };
  mcpTools?: Array<{ name: string; suite: string; description: string }>;
  mcpToolCount?: number;
  stats?: {
    totalExecutions: number;
    totalMcpCalls: number;
    crisisTrips: number;
    openSafetyCases: number;
    suspendedSagas: number;
  };
  executions?: LiveExecution[];
  mcpInvocations?: LiveMcpCall[];
  sagas?: LiveSaga[];
}

export function WorkflowOrchestrationPanel() {
  const [data, setData] = useState<LiveOrchestrationPayload | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [streamStatus, setStreamStatus] = useState<"live" | "polling">("polling");
  const [resumingSessionId, setResumingSessionId] = useState<string | null>(null);

  const loadSnapshot = useCallback(async () => {
    try {
      const res = await fetch("/api/peercove/orchestration/live", { cache: "no-store" });
      if (res.ok) {
        const json = (await res.json()) as LiveOrchestrationPayload;
        setData(json);
      }
    } catch {
      // ignore transient poll errors
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSnapshot();
    let es: EventSource | null = null;
    try {
      es = new EventSource("/api/peercove/orchestration/stream");
      es.onopen = () => setStreamStatus("live");
      es.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(evt.data);
          if (parsed?.type && parsed.type !== "connected") {
            void loadSnapshot();
          } else {
            setStreamStatus("live");
          }
        } catch {
          // ignore keepalive
        }
      };
      es.onerror = () => setStreamStatus("polling");
    } catch {
      setStreamStatus("polling");
    }

    const timer = setInterval(() => void loadSnapshot(), 15000);
    return () => {
      es?.close();
      clearInterval(timer);
    };
  }, [loadSnapshot]);

  const handleResumeSaga = async (sessionId: string) => {
    setResumingSessionId(sessionId);
    try {
      const res = await fetch(`/api/peercove/sagas/${encodeURIComponent(sessionId)}/resume`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          listener_id: "usr-demo-listener-01",
          listener_name: "Aarav Sharma (Verified Peer Listener)",
          wait_duration_seconds: 1.5,
        }),
      });
      if (res.ok) {
        toast.success("Listener Saga Resumed", {
          description: `Session ${sessionId.slice(0, 12)} transitioned to CONNECTED in MemorySaver + PostgreSQL.`,
        });
        void loadSnapshot();
      } else {
        const err = await res.json().catch(() => ({}));
        toast.error(err?.detail || "Could not resume saga (checkpoint may have expired).");
      }
    } catch {
      toast.error("Failed to reach Engine 2 saga resume endpoint.");
    } finally {
      setResumingSessionId(null);
    }
  };

  const latestExecution = data?.executions?.[0] ?? null;
  const stats = data?.stats;
  const mcpTools = data?.mcpTools ?? [];

  return (
    <Card className="border-border/70 shadow-xs">
      <CardHeader className="pb-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <CardTitle className="text-base font-bold flex items-center gap-2">
            <Cpu className="size-4 text-emerald-600" />
            Workflow C: Live Multi-Agent Orchestration & Safety Sentinel Telemetry
          </CardTitle>
          <CardDescription className="text-xs">
            Real-time 7-node LangGraph StateGraph, &lt;2ms deterministic Safety Sentinel, PostgreSQL execution ledger, and 12 Typed MCP Gateway tools.
          </CardDescription>
        </div>

        <div className="flex items-center gap-2">
          <Badge
            variant="outline"
            className={`text-[11px] gap-1.5 ${
              streamStatus === "live"
                ? "border-emerald-500 text-emerald-700 dark:text-emerald-300 bg-emerald-50/70 dark:bg-emerald-950/30"
                : "border-amber-400 text-amber-700"
            }`}
          >
            <Activity className="size-3" />
            {streamStatus === "live" ? "SSE Live Stream" : "Polling Sync"}
          </Badge>
          <Badge variant="secondary" className="text-[11px] font-mono">
            Engine 2: {data?.telemetry?.online ? "ONLINE :8018" : "OFFLINE"}
          </Badge>
          <Button
            size="xs"
            variant="outline"
            onClick={() => void loadSnapshot()}
            disabled={isLoading}
            className="h-7 gap-1 text-xs"
          >
            <RefreshCw className={`size-3 ${isLoading ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>
      </CardHeader>

      <CardContent className="space-y-5">
        {/* KPI Strip synced from PostgreSQL */}
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          <div className="p-3 rounded-xl border border-border/60 bg-muted/20">
            <div className="text-[11px] text-muted-foreground font-medium">Agent Runs (DB)</div>
            <div className="text-xl font-bold font-mono">{stats?.totalExecutions ?? 0}</div>
          </div>
          <div className="p-3 rounded-xl border border-border/60 bg-muted/20">
            <div className="text-[11px] text-muted-foreground font-medium">MCP Gateway Calls</div>
            <div className="text-xl font-bold font-mono text-emerald-600">{stats?.totalMcpCalls ?? 0}</div>
          </div>
          <div className="p-3 rounded-xl border border-border/60 bg-muted/20">
            <div className="text-[11px] text-muted-foreground font-medium">Sentinel Trips</div>
            <div className="text-xl font-bold font-mono text-rose-600">{stats?.crisisTrips ?? 0}</div>
          </div>
          <div className="p-3 rounded-xl border border-border/60 bg-muted/20">
            <div className="text-[11px] text-muted-foreground font-medium">Suspended Sagas</div>
            <div className="text-xl font-bold font-mono text-amber-600">{stats?.suspendedSagas ?? 0}</div>
          </div>
          <div className="p-3 rounded-xl border border-border/60 bg-muted/20">
            <div className="text-[11px] text-muted-foreground font-medium">MCP Catalog</div>
            <div className="text-xl font-bold font-mono">{data?.mcpToolCount ?? mcpTools.length} Tools</div>
          </div>
        </div>

        {/* 7 LangGraph Nodes Grid */}
        <div className="space-y-2">
          <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
            <GitBranch className="size-3.5 text-emerald-600" />
            Stepped-Care 7-Node StateGraph
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2">
            {SEVEN_LANGGRAPH_NODES.map((node) => {
              const isLatest = latestExecution?.active_node === node.id;
              return (
                <div
                  key={node.id}
                  className={`p-2.5 rounded-xl border text-xs transition-all ${
                    isLatest
                      ? "border-emerald-500 bg-emerald-50/70 dark:bg-emerald-950/40 shadow-xs"
                      : "border-border/60 bg-card/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="font-semibold truncate">{node.label}</span>
                    {isLatest && <Zap className="size-3 text-emerald-600 shrink-0 animate-pulse" />}
                  </div>
                  <p className="text-[10px] text-muted-foreground mt-1 line-clamp-2">{node.desc}</p>
                </div>
              );
            })}
          </div>
        </div>

        {/* Suspended / Active Listener Match Sagas */}
        {(data?.sagas?.length ?? 0) > 0 && (
          <div className="space-y-2">
            <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
              <Bot className="size-3.5 text-amber-600" />
              Peer Listener Sagas (MemorySaver Checkpoints)
            </div>
            <div className="space-y-2">
              {data!.sagas!.slice(0, 5).map((saga) => (
                <div
                  key={saga.session_id}
                  className="p-3 rounded-xl border border-border/60 bg-muted/20 flex flex-wrap items-center justify-between gap-2 text-xs"
                >
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-semibold">{saga.session_id}</span>
                      <Badge
                        variant="outline"
                        className={
                          saga.saga_status === "CONNECTED"
                            ? "border-emerald-500 text-emerald-700 text-[10px]"
                            : "border-amber-500 text-amber-700 text-[10px]"
                        }
                      >
                        {saga.saga_status}
                      </Badge>
                    </div>
                    <p className="text-[11px] text-muted-foreground">
                      Member: {saga.member_id} · Listener: {saga.matched_listener_name || "Pending Assignment"}
                    </p>
                  </div>
                  {saga.saga_status === "AWAITING_HUMAN_ACCEPTANCE" && (
                    <Button
                      size="xs"
                      onClick={() => void handleResumeSaga(saga.session_id)}
                      disabled={resumingSessionId === saga.session_id}
                      className="h-7 bg-[#236B54] hover:bg-[#1a5240] text-white text-[11px] gap-1"
                    >
                      <CheckCircle2 className="size-3" />
                      {resumingSessionId === saga.session_id ? "Resuming..." : "Approve & Resume Saga"}
                    </Button>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Recent Executions + MCP Invocations Tables */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="space-y-2">
            <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
              <ShieldAlert className="size-3.5 text-emerald-600" />
              Recent Agent Executions (PostgreSQL)
            </div>
            <div className="rounded-xl border border-border/60 overflow-hidden">
              <Table>
                <TableHeader>
                  <TableRow className="text-[11px]">
                    <TableHead>Node</TableHead>
                    <TableHead>Tier</TableHead>
                    <TableHead>Sentinel</TableHead>
                    <TableHead className="text-right">Channel</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(data?.executions ?? []).slice(0, 6).map((ex) => (
                    <TableRow key={ex.id} className="text-xs">
                      <TableCell className="font-mono font-medium">
                        {ex.active_node}
                        {ex.is_crisis && (
                          <Badge className="ml-1.5 bg-rose-600 text-white text-[9px] py-0">CRISIS</Badge>
                        )}
                      </TableCell>
                      <TableCell>Tier {ex.active_tier}</TableCell>
                      <TableCell className="font-mono text-[11px]">
                        {ex.sentinel_latency_ms != null ? `${ex.sentinel_latency_ms}ms` : "—"}
                      </TableCell>
                      <TableCell className="text-right text-[11px] text-muted-foreground">
                        {ex.source_channel}
                      </TableCell>
                    </TableRow>
                  ))}
                  {(data?.executions?.length ?? 0) === 0 && (
                    <TableRow>
                      <TableCell colSpan={4} className="text-center text-xs text-muted-foreground py-4">
                        Send a message in Member Sanctuary Chat or Voice Intake to record live runs.
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
            </div>
          </div>

          <div className="space-y-2">
            <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
              <Wrench className="size-3.5 text-blue-600" />
              MCP Gateway Tool Invocations (PostgreSQL)
            </div>
            <div className="rounded-xl border border-border/60 overflow-hidden">
              <Table>
                <TableHeader>
                  <TableRow className="text-[11px]">
                    <TableHead>Tool</TableHead>
                    <TableHead>Suite</TableHead>
                    <TableHead className="text-right">Latency</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(data?.mcpInvocations ?? []).slice(0, 6).map((inv) => (
                    <TableRow key={inv.id} className="text-xs">
                      <TableCell className="font-mono font-medium">{inv.tool_name}</TableCell>
                      <TableCell className="text-[11px] text-muted-foreground">{inv.suite}</TableCell>
                      <TableCell className="text-right font-mono text-[11px]">
                        {inv.latency_ms != null ? `${inv.latency_ms}ms` : "ok"}
                      </TableCell>
                    </TableRow>
                  ))}
                  {(data?.mcpInvocations?.length ?? 0) === 0 && (
                    <TableRow>
                      <TableCell colSpan={3} className="text-center text-xs text-muted-foreground py-4">
                        Waiting for Engine 2 MCP tool calls...
                      </TableCell>
                    </TableRow>
                  )}
                </TableBody>
              </Table>
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
