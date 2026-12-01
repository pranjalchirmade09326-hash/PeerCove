import { NextResponse } from "next/server";
import { getPeerCoveAuthSession } from "@/modules/server/peercove/api-client";
import { getServerSession } from "@/modules/server/auth/get-session";
import { getAuthToken } from "@/modules/server/auth/jwt-token";

export const dynamic = "force-dynamic";

export async function GET() {
  const identity = await getPeerCoveAuthSession().catch(() => null);
  const serverSession = await getServerSession().catch(() => null);
  const sessionToken = serverSession?.session?.token;
  const bearer =
    typeof sessionToken === "string" && sessionToken.split(".").length === 3
      ? sessionToken
      : await getAuthToken().catch(() => "");

  const apiUrl = (process.env.PEERCOVE_API_URL || "http://127.0.0.1:8080").replace("127.0.0.1", "localhost");
  const wsBaseUrl = apiUrl.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:").replace(/\/$/, "");

  return NextResponse.json({
    userId: identity?.id || serverSession?.user?.id || "usr-demo-member-01",
    userName: identity?.name || serverSession?.user?.name || "Member",
    token: bearer,
    wsBaseUrl,
  });
}
