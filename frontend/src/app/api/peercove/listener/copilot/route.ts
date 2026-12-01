import { NextResponse } from "next/server";
import { createPeerCoveApiClient } from "@/modules/server/peercove/api-client";

export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  let body: {
    conversationId?: string;
    topic?: string;
    recentMessages?: Array<{ text?: string; content?: string; sender?: string }>;
  } = {};
  try {
    body = await req.json();
  } catch {
    body = {};
  }

  const convId = body.conversationId || "live-session";

  try {
    const { request } = await createPeerCoveApiClient();
    const data = await request(`/api/v1/peer/conversations/${encodeURIComponent(convId)}/copilot`, {
      method: "POST",
      body: JSON.stringify({
        topic: body.topic || "Peer Support Check-in",
        recent_messages: body.recentMessages || [],
      }),
    });
    return NextResponse.json(data);
  } catch (err) {
    console.warn("[listener/copilot] Fallback non-clinical suggestions:", err);
    return NextResponse.json({
      conversation_id: convId,
      non_clinical_notice: "Peer Support Copilot • Review before sending • Not medical or diagnostic guidance",
      suggestions: [
        {
          id: "cop-fallback-1",
          prompt: "I hear how heavy this has felt. Would you like me to just listen right now, or take one calm 4-7-8 breath together?",
          rationale: "Honors member agency and offers non-clinical grounding",
          category: "Member Agency",
        },
        {
          id: "cop-fallback-2",
          prompt: "What feels like the single heaviest weight on your mind today?",
          rationale: "Gently invites the member to focus on one priority at their pace",
          category: "Reflective Listening",
        },
        {
          id: "cop-fallback-3",
          prompt: "Have you noticed what usually brings you even a small sense of relief in moments like this?",
          rationale: "Highlights everyday coping anchors without clinical framing",
          category: "Strengths Affirmation",
        },
      ],
    });
  }
}
