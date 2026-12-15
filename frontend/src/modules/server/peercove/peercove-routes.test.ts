import { describe, it, expect, vi, beforeEach } from "vitest";
import { NextRequest } from "next/server";

const mockApiRequest = vi.fn();
const mockCreatePeerCoveApiClient = vi.fn(async () => ({
  identity: { id: "usr-demo-supervisor-01", name: "Dr. Meera Nair", email: "supervisor@peercove.test" },
  request: mockApiRequest,
}));

vi.mock("@/modules/server/peercove/api-client", () => ({
  createPeerCoveApiClient: () => mockCreatePeerCoveApiClient(),
}));

vi.mock("@/modules/server/peercove/agent-bridge", () => ({
  fetchAgentTelemetry: vi.fn(async () => ({
    online: true,
    health: { status: "ok" },
    metrics: { circuitBreakerTripsTotal: 0, activeSuspendedSagas: 0, agentTokenUsageTotal: 0 },
  })),
}));

import { PUT as putEligibility } from "@/app/api/peercove/supervisor/listeners/[id]/eligibility/route";
import { PUT as putTrainingVerify } from "@/app/api/peercove/supervisor/training-reviews/[id]/verify/route";
import { PUT as putConductResolve } from "@/app/api/peercove/supervisor/conduct-reports/[id]/resolve/route";
import { GET as getAdminTelemetry } from "@/app/api/peercove/admin/telemetry/route";

describe("BUG-8 & BUG-9: Supervisor PUT routes and Admin Telemetry route", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("supervisor eligibility PUT passes JSON.stringify(body) and propagates 422/401", async () => {
    mockApiRequest.mockResolvedValueOnce({ success: true, eligibilityState: "suspended" });
    const req = new NextRequest("http://localhost:4000/api/peercove/supervisor/listeners/lst-1/eligibility", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ eligibilityState: "suspended", reason: "Audit review" }),
    });

    const res = await putEligibility(req, { params: Promise.resolve({ id: "lst-1" }) });
    expect(res.status).toBe(200);
    expect(mockApiRequest).toHaveBeenCalledWith(
      "/api/v1/supervisors/pod/listeners/lst-1/eligibility",
      {
        method: "PUT",
        body: JSON.stringify({ eligibilityState: "suspended", reason: "Audit review" }),
      },
    );

    const err422 = Object.assign(new Error("Validation failed"), { status: 422 });
    mockApiRequest.mockRejectedValueOnce(err422);
    const req422 = new NextRequest("http://localhost:4000/api/peercove/supervisor/listeners/lst-1/eligibility", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const res422 = await putEligibility(req422, { params: Promise.resolve({ id: "lst-1" }) });
    expect(res422.status).toBe(422);

    const err401 = Object.assign(new Error("Unauthorized"), { status: 401 });
    mockApiRequest.mockRejectedValueOnce(err401);
    const req401 = new NextRequest("http://localhost:4000/api/peercove/supervisor/listeners/lst-1/eligibility", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const res401 = await putEligibility(req401, { params: Promise.resolve({ id: "lst-1" }) });
    expect(res401.status).toBe(401);
  });

  it("supervisor training-reviews verify PUT passes JSON.stringify(body), propagates 4xx, and uses non-clinical fallback label", async () => {
    mockApiRequest.mockResolvedValueOnce({ success: true, status: "verified" });
    const req = new NextRequest("http://localhost:4000/api/peercove/supervisor/training-reviews/trn-1/verify", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: "verified" }),
    });

    const res = await putTrainingVerify(req, { params: Promise.resolve({ id: "trn-1" }) });
    expect(res.status).toBe(200);
    expect(mockApiRequest).toHaveBeenCalledWith(
      "/api/v1/supervisors/pod/training-reviews/trn-1/verify",
      {
        method: "PUT",
        body: JSON.stringify({ status: "verified" }),
      },
    );

    const err422 = Object.assign(new Error("Invalid status"), { status: 422 });
    mockApiRequest.mockRejectedValueOnce(err422);
    const res422 = await putTrainingVerify(
      new NextRequest("http://localhost:4000/api/peercove/supervisor/training-reviews/trn-1/verify", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: "bad" }),
      }),
      { params: Promise.resolve({ id: "trn-1" }) },
    );
    expect(res422.status).toBe(422);

    // Network/5xx offline fallback uses non-clinical label
    mockApiRequest.mockRejectedValueOnce(new Error("Backend offline"));
    const resFallback = await putTrainingVerify(
      new NextRequest("http://localhost:4000/api/peercove/supervisor/training-reviews/trn-1/verify", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: "verified" }),
      }),
      { params: Promise.resolve({ id: "trn-1" }) },
    );
    expect(resFallback.status).toBe(200);
    const fallbackJson = await resFallback.json();
    expect(fallbackJson.verifiedBy).toBe("PeerCove Listener Supervisor");
  });

  it("supervisor conduct-reports resolve PUT passes JSON.stringify(body) and propagates 422/401", async () => {
    mockApiRequest.mockResolvedValueOnce({ success: true, decision: "cleared_with_guidance" });
    const req = new NextRequest("http://localhost:4000/api/peercove/supervisor/conduct-reports/rep-1/resolve", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision: "cleared_with_guidance", notes: "Coaching sent" }),
    });

    const res = await putConductResolve(req, { params: Promise.resolve({ id: "rep-1" }) });
    expect(res.status).toBe(200);
    expect(mockApiRequest).toHaveBeenCalledWith(
      "/api/v1/supervisors/pod/conduct-reports/rep-1/resolve",
      {
        method: "PUT",
        body: JSON.stringify({ decision: "cleared_with_guidance", notes: "Coaching sent" }),
      },
    );

    const err422 = Object.assign(new Error("Missing decision"), { status: 422 });
    mockApiRequest.mockRejectedValueOnce(err422);
    const res422 = await putConductResolve(
      new NextRequest("http://localhost:4000/api/peercove/supervisor/conduct-reports/rep-1/resolve", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      }),
      { params: Promise.resolve({ id: "rep-1" }) },
    );
    expect(res422.status).toBe(422);

    const err401 = Object.assign(new Error("Unauthorized"), { status: 401 });
    mockApiRequest.mockRejectedValueOnce(err401);
    const res401 = await putConductResolve(
      new NextRequest("http://localhost:4000/api/peercove/supervisor/conduct-reports/rep-1/resolve", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      }),
      { params: Promise.resolve({ id: "rep-1" }) },
    );
    expect(res401.status).toBe(401);
  });

  it("admin telemetry GET calls /health (not /api/v1/health) on Core FastAPI", async () => {
    mockApiRequest.mockResolvedValueOnce({ status: "ok", service: "peercove-fastapi" });

    const res = await getAdminTelemetry();
    expect(res.status).toBe(200);
    expect(mockApiRequest).toHaveBeenCalledWith("/health");
    const json = await res.json();
    expect(json.healthCheck).toEqual({ status: "ok", service: "peercove-fastapi" });
  });
});
