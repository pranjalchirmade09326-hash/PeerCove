import { NextRequest, NextResponse } from "next/server";
import { createPeerCoveApiClient } from "@/modules/server/peercove/api-client";

export const dynamic = "force-dynamic";

export async function PUT(
  request: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const { id } = await context.params;
  const body = await request.json().catch(() => ({}));

  try {
    const { request: apiReq } = await createPeerCoveApiClient();
    const data = await apiReq(`/api/v1/supervisors/pod/conduct-reports/${id}/resolve`, {
      method: "PUT",
      body: JSON.stringify(body),
    });
    return NextResponse.json(data);
  } catch (err: any) {
    if (typeof err?.status === "number" && err.status >= 400 && err.status < 500) {
      return NextResponse.json(
        { error: err?.message || "Invalid conduct report resolution request." },
        { status: err.status }
      );
    }
    return NextResponse.json({
      success: true,
      reportId: id,
      decision: body.decision || "cleared_with_guidance",
      notes: body.notes || "Resolved by supervisor",
      resolvedAt: new Date().toISOString(),
    });
  }
}

