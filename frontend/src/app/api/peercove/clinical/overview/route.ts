import { NextResponse } from "next/server";
import { createPeerCoveApiClient } from "@/modules/server/peercove/api-client";

export const dynamic = "force-dynamic";

export async function GET() {
  try {
    const { request } = await createPeerCoveApiClient();
    const [
      patients,
      practitioners,
      episodes,
      encounters,
      conditions,
      assessments,
      notes,
      carePlans,
      medicationRequests,
    ] = await Promise.all([
      request("/api/v1/clinical/patients").catch(() => []),
      request("/api/v1/clinical/practitioners").catch(() => []),
      request("/api/v1/clinical/episodes").catch(() => []),
      request("/api/v1/clinical/encounters").catch(() => []),
      request("/api/v1/clinical/conditions").catch(() => []),
      request("/api/v1/clinical/assessments").catch(() => []),
      request("/api/v1/clinical/notes").catch(() => []),
      request("/api/v1/clinical/care-plans").catch(() => []),
      request("/api/v1/clinical/medication-requests").catch(() => []),
    ]);

    return NextResponse.json({
      live: true,
      patients,
      practitioners,
      episodes,
      encounters,
      conditions,
      assessments,
      notes,
      carePlans,
      medicationRequests,
    });
  } catch (err: any) {
    return NextResponse.json(
      { live: false, error: err?.message || "Clinical EMR API unavailable" },
      { status: err?.status || 503 },
    );
  }
}
