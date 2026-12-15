import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

vi.mock("server-only", () => ({}));

const mockGetServerSession = vi.fn();
vi.mock("@/modules/server/auth/get-session", () => ({
  getServerSession: (...args: unknown[]) => mockGetServerSession(...args),
}));

vi.mock("next/headers", () => ({
  headers: vi.fn(async () => new Headers()),
  cookies: vi.fn(async () => ({
    get: vi.fn(() => undefined),
    set: vi.fn(),
  })),
}));

import {
  createPeerCoveApiClient,
  getPeerCoveAuthSession,
} from "@/modules/server/peercove/api-client";

describe("PeerCove API Client (BUG-1 loopback HTTP in production)", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.clearAllMocks();
    mockGetServerSession.mockResolvedValue({
      user: {
        id: "usr-demo-member-01",
        name: "Priya Sharma",
        email: "member@peercove.test",
      },
      session: {
        token: "header.payload.signature",
      },
    });
    globalThis.fetch = vi.fn(async () =>
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    ) as unknown as typeof fetch;
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    globalThis.fetch = originalFetch;
  });

  it.each([
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    "http://[::1]:8080",
  ])(
    "allows loopback URL %s in NODE_ENV=production",
    async (apiUrl) => {
      vi.stubEnv("NODE_ENV", "production");
      vi.stubEnv("PEERCOVE_API_URL", apiUrl);

      const client = await createPeerCoveApiClient();
      expect(client.identity.id).toBe("usr-demo-member-01");
      expect(globalThis.fetch).toHaveBeenCalledTimes(1);
      const [calledUrl, init] = (globalThis.fetch as ReturnType<typeof vi.fn>).mock.calls[0];
      expect(String(calledUrl)).toBe(new URL("/api/v1/members/me/provision", apiUrl).toString());
      expect((init.headers as Record<string, string>).Authorization).toBe(
        "Bearer header.payload.signature",
      );
    },
  );

  it("rejects non-loopback HTTP PEERCOVE_API_URL in NODE_ENV=production", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("PEERCOVE_API_URL", "http://api.example.com");

    await expect(createPeerCoveApiClient()).rejects.toThrow(
      "PEERCOVE_API_URL must use HTTPS in production.",
    );
  });

  it("allows HTTPS PEERCOVE_API_URL for non-loopback hosts in NODE_ENV=production", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("PEERCOVE_API_URL", "https://api.example.com");

    const client = await createPeerCoveApiClient();
    expect(client.identity.id).toBe("usr-demo-member-01");
  });

  it("fails closed in getPeerCoveAuthSession when NODE_ENV=production and no session exists", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("BETTER_AUTH_URL", "http://127.0.0.1:5001");
    mockGetServerSession.mockResolvedValue(null);
    globalThis.fetch = vi.fn(async () => new Response(null, { status: 401 })) as unknown as typeof fetch;

    const identity = await getPeerCoveAuthSession();
    expect(identity).toBeNull();
  });
});
