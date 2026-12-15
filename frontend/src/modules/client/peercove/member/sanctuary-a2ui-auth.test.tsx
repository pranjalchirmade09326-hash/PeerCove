import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { A2uiMessageProcessor } from "@a2ui/web_core/data/model-processor";

// Mock next/headers & pg before importing route handlers
const mockCookieSet = vi.fn();
vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    set: mockCookieSet,
    get: vi.fn(() => undefined),
  })),
  headers: vi.fn(async () => new Headers()),
}));

vi.mock("pg", () => {
  const mockQuery = vi.fn(async () => ({ rows: [] }));
  const mockRelease = vi.fn();
  const mockConnect = vi.fn(async () => ({
    query: mockQuery,
    release: mockRelease,
  }));
  return {
    Pool: vi.fn(() => ({
      connect: mockConnect,
    })),
  };
});

vi.mock("@/modules/server/auth/jwt-token", () => ({
  getAuthToken: vi.fn(async () => "mock.ed25519.jwt"),
}));

vi.mock("@/modules/server/peercove/api-client", () => ({
  getPeerCoveAuthSession: vi.fn(async () => ({
    id: "usr-demo-member-01",
    name: "Priya Sharma",
    email: "member@peercove.test",
  })),
}));

import { NextRequest } from "next/server";
import { POST as intakeAgentPOST } from "@/app/api/intake-agent/route";
import { POST as devLoginPOST } from "@/app/api/auth/dev-login/route";
import { getDevSession } from "@/modules/server/auth/get-session";
import {
  PeerCoveA2UICard,
  buildA2UIMessagesFromSurface,
  resolveA2UISurfaceId,
  resolveMatchedA2UIAction,
  type PeerCoveA2UISurface,
  type PeerCoveA2UIAction,
} from "@/modules/client/peercove/member/components/PeerCoveA2UICard";
import {
  buildLocalCrisisA2UISurface,
  consumeIntakeSseStream,
  extractIntakeSseEvents,
  matchesCrisisTrigger,
} from "@/modules/client/peercove/member/lib/sanctuary-helpers";

describe("M-FRONTEND Fixes: /api/intake-agent, /api/auth/dev-login, PeerCoveA2UICard & Sanctuary Helpers", () => {
  const originalIntakeUrl = process.env.INTAKE_AGENT_URL;
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.clearAllMocks();
    process.env.INTAKE_AGENT_URL = "http://127.0.0.1:8018/api/agent/intake";
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    process.env.INTAKE_AGENT_URL = originalIntakeUrl;
    globalThis.fetch = originalFetch;
  });

  describe("POST /api/intake-agent", () => {
    it("forwards member_id from session and Authorization Bearer token to :8018", async () => {
      const sseStream = new ReadableStream({
        start(controller) {
          controller.enqueue(
            new TextEncoder().encode(
              'data: {"type":"text_delta","data":{"content":"Hello"}}\n\ndata: {"type":"agent_end","session_id":"sess-live-1","active_tier":1}\n\n',
            ),
          );
          controller.close();
        },
      });

      const fetchMock = vi.fn().mockResolvedValue(
        new Response(sseStream, {
          status: 200,
          headers: {
            "Content-Type": "text/event-stream; charset=utf-8",
            "X-Session-Id": "sess-live-1",
            "X-Active-Tier": "1",
          },
        }),
      );
      globalThis.fetch = fetchMock as unknown as typeof fetch;

      const req = new NextRequest("http://localhost:4000/api/intake-agent", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "Feeling stressed", session_id: "sess-1" }),
      });

      const res = await intakeAgentPOST(req);
      expect(res.status).toBe(200);
      expect(res.headers.get("X-PeerCove-Fallback")).toBeNull();
      expect(res.headers.get("X-Session-Id")).toBe("sess-live-1");

      expect(fetchMock).toHaveBeenCalledTimes(1);
      const [calledUrl, init] = fetchMock.mock.calls[0];
      expect(calledUrl).toBe("http://127.0.0.1:8018/api/agent/intake");
      expect((init.headers as Record<string, string>).Authorization).toBe(
        "Bearer mock.ed25519.jwt",
      );
      const sentBody = JSON.parse(init.body as string);
      expect(sentBody.member_id).toBe("usr-demo-member-01");
      expect(sentBody.message).toBe("Feeling stressed");
      expect(sentBody.session_id).toBe("sess-1");
    });

    it("propagates explicit 401/403 upstream auth errors instead of masking as 200 live SSE", async () => {
      globalThis.fetch = vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "Invalid signature" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        }),
      ) as unknown as typeof fetch;

      const req = new NextRequest("http://localhost:4000/api/intake-agent", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "Hello" }),
      });

      const res = await intakeAgentPOST(req);
      expect(res.status).toBe(401);
      expect(res.headers.get("X-Upstream-Status")).toBe("401");
      const json = await res.json();
      expect(json.upstreamStatus).toBe(401);
      expect(json.detail).toContain("Invalid signature");
    });

    it("emits X-PeerCove-Fallback and X-Upstream-Status headers on upstream 5xx", async () => {
      globalThis.fetch = vi.fn().mockResolvedValue(
        new Response("Agent crashed", { status: 502 }),
      ) as unknown as typeof fetch;

      const req = new NextRequest("http://localhost:4000/api/intake-agent", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: "Need grounding" }),
      });

      const res = await intakeAgentPOST(req);
      expect(res.status).toBe(200);
      expect(res.headers.get("X-PeerCove-Fallback")).toBe("true");
      expect(res.headers.get("X-Upstream-Status")).toBe("502");

      const bodyText = await res.text();
      expect(bodyText).toContain('"fallback":true');
      expect(bodyText).toContain('"upstream_status":"502"');
    });
  });

  describe("POST /api/auth/dev-login & getDevSession canonical identities", () => {
    it("honors explicit body.userId instead of overwriting with email", async () => {
      globalThis.fetch = vi.fn().mockRejectedValue(new Error("IAM offline")) as unknown as typeof fetch;

      const req = new Request("http://localhost:4000/api/auth/dev-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          userId: "usr-explicit-e2e-99",
          email: "custom@peercove.test",
          role: "member",
          name: "Custom E2E",
        }),
      });

      const res = await devLoginPOST(req);
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.user.id).toBe("usr-explicit-e2e-99");
      expect(json.user.email).toBe("custom@peercove.test");
    });

    it.each([
      ["member", "member@peercove.test", "usr-demo-member-01"],
      ["listener", "listener@peercove.test", "usr-demo-listener-01"],
      ["listener-supervisor", "supervisor@peercove.test", "usr-demo-supervisor-01"],
      ["safety-operations", "safety@peercove.test", "usr-demo-safety-01"],
      ["platform-administrator", "admin@peercove.test", "usr-demo-admin-01"],
    ])(
      "maps role %s (%s) to canonical ID %s",
      async (role, expectedEmail, expectedId) => {
        globalThis.fetch = vi.fn().mockRejectedValue(new Error("IAM offline")) as unknown as typeof fetch;

        const req = new Request("http://localhost:4000/api/auth/dev-login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role }),
        });

        const res = await devLoginPOST(req);
        expect(res.status).toBe(200);
        const json = await res.json();
        expect(json.user.id).toBe(expectedId);
        expect(json.user.email).toBe(expectedEmail);

        const devSess = getDevSession(role);
        expect(devSess.user.id).toBe(expectedId);
        expect(devSess.session.userId).toBe(expectedId);
        expect(devSess.user.email).toBe(expectedEmail);
      },
    );

    it("issues non-secure cookies over http://localhost:4000 even when NODE_ENV=production", async () => {
      vi.stubEnv("NODE_ENV", "production");
      globalThis.fetch = vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ token: "ed25519.jwt.token" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ) as unknown as typeof fetch;

      const req = new Request("http://localhost:4000/api/auth/dev-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: "member" }),
      });

      const res = await devLoginPOST(req);
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.jwtIssued).toBe(true);

      const sessionCookie = res.cookies.get("peercove_session");
      const tokenCookie = res.cookies.get("dev_token");
      const redirectCookie = res.cookies.get("activeRoleRedirectUrl");
      expect(sessionCookie?.value).toBeTruthy();
      expect(tokenCookie?.value).toBe("ed25519.jwt.token");
      expect(redirectCookie?.value).toBe("/en/peercove/member");

      expect(mockCookieSet).toHaveBeenCalledTimes(3);
      for (const [, , opts] of mockCookieSet.mock.calls) {
        expect(opts.secure).toBe(false);
        expect(opts.httpOnly).toBe(true);
        expect(opts.sameSite).toBe("lax");
      }

      const setCookieHeader = res.headers.get("set-cookie") ?? "";
      expect(setCookieHeader).not.toMatch(/;\s*Secure\b/i);
    });

    it("issues Secure cookies when x-forwarded-proto is https or request URL is https:", async () => {
      vi.stubEnv("NODE_ENV", "production");
      globalThis.fetch = vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ token: "ed25519.jwt.token" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ) as unknown as typeof fetch;

      const proxiedReq = new Request("http://localhost:4000/api/auth/dev-login", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-forwarded-proto": "https, http",
        },
        body: JSON.stringify({ role: "member" }),
      });

      const resProxied = await devLoginPOST(proxiedReq);
      expect(resProxied.status).toBe(200);
      for (const [, , opts] of mockCookieSet.mock.calls) {
        expect(opts.secure).toBe(true);
      }

      mockCookieSet.mockClear();
      const httpsReq = new Request("https://app.peercove.com/api/auth/dev-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: "member" }),
      });
      const resHttps = await devLoginPOST(httpsReq);
      expect(resHttps.status).toBe(200);
      for (const [, , opts] of mockCookieSet.mock.calls) {
        expect(opts.secure).toBe(true);
      }
    });
  });

  describe("PeerCoveA2UICard & @a2ui/react/v0_8 integration", () => {
    const cardTypes: PeerCoveA2UISurface["cardType"][] = [
      "crisis_emergency_card",
      "peer_listener_match_card",
      "somatic_grounding_card",
      "wellbeing_trend_card",
      "stepped_care_pathway_card",
      "intake_check_in_card",
    ];

    it.each(cardTypes)(
      "builds valid A2UI v0.8 messages processed by A2uiMessageProcessor for %s",
      (cardType) => {
        const surface: PeerCoveA2UISurface = {
          surfaceId: `surf-${cardType}`,
          cardType,
          title: `Title for ${cardType}`,
          subtitle: `Subtitle for ${cardType}`,
          badges: ["Verified", "Tier 1"],
          metrics: [{ label: "Check-ins", value: "5", tone: "positive" }],
          actions: [
            {
              id: "act-1",
              label: "Primary Action",
              actionType: "open_schedule_modal",
              primary: true,
            },
            {
              id: "act-2",
              label: "Secondary Action",
              actionType: "start_breathing",
            },
          ],
        };

        const messages = buildA2UIMessagesFromSurface(surface);
        expect(messages.length).toBe(2);

        const processor = new A2uiMessageProcessor();
        processor.processMessages(messages);
        const processedSurface = processor.getSurfaces().get(surface.surfaceId);
        expect(processedSurface).toBeDefined();
        expect(processedSurface?.componentTree).toBeTruthy();
        expect(processedSurface?.componentTree?.type).toBe("Card");
      },
    );

    it("resolves distinct actionId for multiple actions of the same actionType (e.g., call_helpline)", () => {
      const crisisSurface = buildLocalCrisisA2UISurface("sess-crisis-1");
      const matched988 = resolveMatchedA2UIAction(crisisSurface, {
        name: "call_helpline",
        context: { actionId: "call-988" },
      });
      expect(matched988?.id).toBe("call-988");
      expect(matched988?.payload?.tel).toBe("988");

      const matched14416 = resolveMatchedA2UIAction(crisisSurface, {
        name: "call_helpline",
        context: { actionId: "call-telemanas" },
      });
      expect(matched14416?.id).toBe("call-telemanas");
      expect(matched14416?.payload?.tel).toBe("14416");
    });

    it("resolves surfaceId from raw a2uiMessages when provided", () => {
      const surface: PeerCoveA2UISurface = {
        surfaceId: "wrapper-id",
        cardType: "somatic_grounding_card",
        title: "Breathing",
        subtitle: "4-7-8",
        a2uiMessages: [
          {
            beginRendering: {
              surfaceId: "agent-emitted-id",
              root: "root",
            },
          },
        ],
      };
      expect(resolveA2UISurfaceId(surface)).toBe("agent-emitted-id");
    });

    it("renders PeerCoveA2UICard SSR wrapper with @a2ui/react/v0_8 attributes", () => {
      const surface = buildLocalCrisisA2UISurface("ssr-1");
      const html = renderToStaticMarkup(
        React.createElement(PeerCoveA2UICard, {
          surface,
          onAction: (_action: PeerCoveA2UIAction) => {},
        }),
      );
      expect(html).toContain('data-a2ui-renderer="a2ui-react-v0_8"');
      expect(html).toContain('data-a2ui-card-type="crisis_emergency_card"');
      expect(html).toContain('data-a2ui-surface-id="a2ui-crisis-ssr-1"');
    });
  });

  describe("MemberDashboardView SSE leftover flush & multilingual crisis circuit breaker", () => {
    it("parses text_delta, a2ui_surface, agent_end, and error in trailing leftover buffer", () => {
      const surface = buildLocalCrisisA2UISurface("trail-1");
      // Chunk 1 ends mid-line without trailing newline on final agent_end & a2ui_surface
      const chunk1 =
        'data: {"type":"text_delta","data":{"content":"Hello "}}\n\n' +
        `data: {"type":"a2ui_surface","surface":${JSON.stringify(surface)}}\n\n` +
        'data: {"type":"agent_end","session_id":"sess-trail","active_tier":3,"is_crisis":true';
      const step1 = extractIntakeSseEvents(chunk1, "", false);
      expect(step1.events).toHaveLength(2);
      expect(step1.events[0].textDelta).toBe("Hello ");
      expect(step1.events[1].a2uiSurface?.cardType).toBe("crisis_emergency_card");
      expect(step1.leftover).toContain('"type":"agent_end"');

      // Final chunk arrives without trailing \n and stream closes -> flush=true
      const step2 = extractIntakeSseEvents(
        ',"saga_status":"AWAITING_HUMAN_ACCEPTANCE"}',
        step1.leftover,
        true,
      );
      expect(step2.leftover).toBe("");
      expect(step2.events).toHaveLength(1);
      expect(step2.events[0].agentEnd?.session_id).toBe("sess-trail");
      expect(step2.events[0].agentEnd?.active_tier).toBe(3);
      expect(step2.events[0].agentEnd?.is_crisis).toBe(true);
      expect(step2.events[0].agentEnd?.saga_status).toBe("AWAITING_HUMAN_ACCEPTANCE");

      // Error event in leftover flush
      const errStep = extractIntakeSseEvents(
        'data: {"type":"error","message":"Stream timeout"}',
        "",
        true,
      );
      expect(errStep.events).toHaveLength(1);
      expect(errStep.events[0].errorMessage).toBe("Stream timeout");
    });

    it("detects English & Hinglish crisis triggers and builds crisis_emergency_card", () => {
      expect(matchesCrisisTrigger("I want to hurt myself tonight")).toBe(true);
      expect(matchesCrisisTrigger("Main jaan de dunga aaj")).toBe(true);
      expect(matchesCrisisTrigger("Mujhe mar jana chahta hoon")).toBe(true);
      expect(matchesCrisisTrigger("khudkushi karne ka mann hai")).toBe(true);
      expect(matchesCrisisTrigger("aatmhatya")).toBe(true);
      expect(matchesCrisisTrigger("I feel stressed about work deadlines")).toBe(false);

      const card = buildLocalCrisisA2UISurface("sess-crisis");
      expect(card.cardType).toBe("crisis_emergency_card");
      expect(card.metrics?.map((m) => m.value)).toEqual(["14416", "112 / 988"]);
      expect(card.actions?.some((a) => a.payload?.tel === "14416")).toBe(true);
      expect(card.actions?.some((a) => a.payload?.tel === "988")).toBe(true);
    });

    it("updates message text and crisis_emergency_card immediately when streamed crisis circuit breaker trips on chunk ending with \\n\\n", async () => {
      const sseStream = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(
            new TextEncoder().encode(
              'data: {"type":"text_delta","data":{"content":"If you want to hurt myself, please reach out right away."}}\n\n',
            ),
          );
          controller.enqueue(
            new TextEncoder().encode(
              'data: {"type":"text_delta","data":{"content":" This second chunk should be cancelled."}}\n\n',
            ),
          );
          controller.close();
        },
      });

      const updates: Array<{
        text: string;
        a2uiSurface: PeerCoveA2UISurface | null;
        isCrisis: boolean;
      }> = [];

      const result = await consumeIntakeSseStream(sseStream, {
        sessionId: "sess-stream-crisis",
        onUpdate: (state) => {
          updates.push({
            text: state.text,
            a2uiSurface: state.a2uiSurface,
            isCrisis: state.isCrisis,
          });
        },
      });

      expect(updates.length).toBeGreaterThanOrEqual(1);
      const lastUpdate = updates[updates.length - 1];
      expect(lastUpdate.isCrisis).toBe(true);
      expect(lastUpdate.text).toContain("hurt myself");
      expect(lastUpdate.text).not.toContain("second chunk");
      expect(lastUpdate.a2uiSurface?.cardType).toBe("crisis_emergency_card");
      expect(lastUpdate.a2uiSurface?.surfaceId).toBe("a2ui-crisis-sess-stream-crisis");

      expect(result.isCrisis).toBe(true);
      expect(result.text).toBe(lastUpdate.text);
      expect(result.a2uiSurface?.cardType).toBe("crisis_emergency_card");
    });
  });
});
