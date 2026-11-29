import { ImageResponse } from "next/og";
import { readFileSync } from "node:fs";
import path from "node:path";

export const alt = "PeerCove — Stepped-Care Peer Mental Wellness & Guided Support";

export const size = {
  width: 1200,
  height: 630,
};

export const contentType = "image/png";

export default function OpenGraphImage() {
  const logoBase64 = readFileSync(
    path.join(process.cwd(), "public", "peercove-logo.png")
  ).toString("base64");
  const logoSrc = `data:image/png;base64,${logoBase64}`;

  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: "64px 72px",
          backgroundColor: "#102F2A",
          color: "#F7FAF8",
        }}
      >
        {/* Top brand lockup matching icon.png & apple-icon.png */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 20,
          }}
        >
          <div
            style={{
              width: 72,
              height: 72,
              borderRadius: 22,
              backgroundColor: "#FFFFFF",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              overflow: "hidden",
            }}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={logoSrc} width={64} height={64} alt="PeerCove" />
          </div>
          <div
            style={{
              fontSize: 38,
              fontWeight: 700,
              letterSpacing: "-0.02em",
              color: "#E8F4EE",
            }}
          >
            PeerCove
          </div>
        </div>

        {/* Center headline */}
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 20,
            maxWidth: 960,
          }}
        >
          <div
            style={{
              fontSize: 60,
              fontWeight: 700,
              lineHeight: 1.1,
              letterSpacing: "-0.03em",
              color: "#FFFFFF",
            }}
          >
            A calm harbor for stepped-care peer mental wellness.
          </div>
          <div
            style={{
              fontSize: 28,
              lineHeight: 1.4,
              color: "#CFE6DA",
            }}
          >
            AI Wellbeing Companion, guided chat &amp; LiveKit voice intake, trained
            Peer Listener rooms, AES-256-GCM journaling, and &lt;2ms Crisis Sentinel.
          </div>
        </div>

        {/* Footer badges */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 16,
          }}
        >
          {[
            "5-Role RBAC",
            "LiveKit Listening Rooms",
            "AES-256-GCM Privacy",
            "Tele-MANAS 14416 · 988",
          ].map((pill) => (
            <div
              key={pill}
              style={{
                padding: "10px 20px",
                borderRadius: 999,
                backgroundColor: "#236B54",
                color: "#E8F4EE",
                fontSize: 20,
                fontWeight: 600,
              }}
            >
              {pill}
            </div>
          ))}
        </div>
      </div>
    ),
    size,
  );
}
