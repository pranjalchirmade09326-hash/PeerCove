import { NextResponse } from "next/server";
import { getPeerCoveAuthSession } from "@/modules/server/peercove/api-client";
import { getAuthToken } from "@/modules/server/auth/jwt-token";

export const dynamic = "force-dynamic";

export async function GET() {
  const apiUrl = (process.env.PEERCOVE_API_URL || "http://127.0.0.1:8080").replace("localhost", "127.0.0.1");
  const identity = await getPeerCoveAuthSession().catch(() => null);
  const bearer = await getAuthToken().catch(() => "dev-jwt-token");

  try {
    const upstream = await fetch(`${apiUrl.replace(/\/$/, "")}/api/v1/orchestration/stream`, {
      headers: {
        Authorization: `Bearer ${bearer}`,
        ...(identity?.id ? { "X-User-Id": identity.id } : {}),
      },
      cache: "no-store",
    });

    if (!upstream.ok || !upstream.body) {
      return NextResponse.json({ error: "Orchestration stream unavailable" }, { status: 503 });
    }

    return new NextResponse(upstream.body, {
      headers: {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        Connection: "keep-alive",
      },
    });
  } catch {
    return NextResponse.json({ error: "Orchestration stream connection failed" }, { status: 503 });
  }
}
