import { NextResponse } from "next/server";
import { createPeerCoveApiClient } from "@/modules/server/peercove/api-client";

async function toggleGoal(id: string) {
  try {
    const { request } = await createPeerCoveApiClient();
    const data = await request(`/api/v1/wellbeing/goals/${id}/toggle`, {
      method: "PUT",
    });
    return NextResponse.json(data);
  } catch {
    return NextResponse.json({
      id,
      status: "completed",
      source: "fallback",
    });
  }
}

export async function PUT(
  _req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  return toggleGoal(id);
}

export async function PATCH(
  _req: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  return toggleGoal(id);
}
