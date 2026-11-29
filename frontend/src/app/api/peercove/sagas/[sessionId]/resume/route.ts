import { NextResponse } from "next/server";
import { resumeAgentSaga } from "@/modules/server/peercove/agent-bridge";

export const dynamic = "force-dynamic";

export async function POST(
  req: Request,
  { params }: { params: Promise<{ sessionId: string }> }
) {
  const { sessionId } = await params;
  if (!sessionId || !sessionId.trim()) {
    return NextResponse.json({ detail: "INVALID_SESSION_ID" }, { status: 400 });
  }

  let body: {
    listener_id?: string;
    listener_name?: string;
    wait_duration_seconds?: number;
  } = {};
  try {
    body = await req.json();
  } catch {
    body = {};
  }

  if (!body.listener_id || !body.listener_name) {
    return NextResponse.json(
      { detail: "listener_id and listener_name are required" },
      { status: 400 }
    );
  }

  try {
    const result = await resumeAgentSaga({
      sessionId,
      listenerId: body.listener_id,
      listenerName: body.listener_name,
      waitDurationSeconds: body.wait_duration_seconds ?? 0,
    });
    return NextResponse.json(result.data, { status: result.status });
  } catch (err) {
    console.warn("[sagas/resume] Engine 2 unreachable:", err);
    return NextResponse.json(
      { detail: "AGENT_ENGINE_UNREACHABLE" },
      { status: 503 }
    );
  }
}
