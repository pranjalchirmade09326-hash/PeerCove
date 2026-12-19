import { NextRequest, NextResponse } from "next/server";
import { createPeerCoveApiClient } from "@/modules/server/peercove/api-client";

export const dynamic = "force-dynamic";

export async function PATCH(
  req: NextRequest,
  context: { params: Promise<{ noteId: string }> },
) {
  try {
    const { noteId } = await context.params;
    const body = await req.json();
    const { request } = await createPeerCoveApiClient();
    const data = await request(`/api/v1/clinical/notes/${encodeURIComponent(noteId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    return NextResponse.json(data);
  } catch (err: any) {
    return NextResponse.json(
      { error: err?.message || "Failed to update clinical note" },
      { status: err?.status || 500 },
    );
  }
}

export async function POST(
  req: NextRequest,
  context: { params: Promise<{ noteId: string }> },
) {
  try {
    const { noteId } = await context.params;
    const body = await req.json();
    const action = body?.action;
    if (!["submit-review", "sign", "amend"].includes(action)) {
      return NextResponse.json({ error: "Invalid note action" }, { status: 400 });
    }
    const { request } = await createPeerCoveApiClient();
    const data = await request(
      `/api/v1/clinical/notes/${encodeURIComponent(noteId)}/${action}`,
      {
        method: "POST",
        body: action === "amend" ? JSON.stringify({ reason: body.reason, addendum: body.addendum }) : undefined,
      },
    );
    return NextResponse.json(data);
  } catch (err: any) {
    return NextResponse.json(
      { error: err?.message || "Failed to process note action" },
      { status: err?.status || 500 },
    );
  }
}
