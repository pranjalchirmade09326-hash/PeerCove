import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { Pool } from "pg";

/**
 * Dev-login & Registration Handler
 *
 * 1. Asynchronously writes to PostgreSQL (port 5433 / peercove):
 *      - app_principals
 *      - member_profiles
 *      - role_assignments
 *      - member_preferences
 *      - iam.user
 *    Without blocking the user response so dashboard navigation is instant.
 *
 * 2. Issues an authenticated `peercove_session` cookie for seamless dashboard access.
 */

const PEERCOVE_ROLES = [
  "member",
  "listener",
  "listener-supervisor",
  "safety-operations",
  "platform-administrator",
] as const;

type PeerCoveRole = (typeof PEERCOVE_ROLES)[number];

const pgConnectionString =
  process.env.PEERCOVE_DATABASE_URL ||
  process.env.DATABASE_URL_PEERCOVE ||
  process.env.DATABASE_URL ||
  "postgresql://peercove:dev-only-change-me@localhost:5433/peercove?schema=public";
const isNeonDb =
  pgConnectionString.includes("neon.tech") ||
  pgConnectionString.includes("sslmode=require");

// Connection pool for PeerCove PostgreSQL (prefers explicit/Neon DATABASE_URL before local fallback)
const pgPool = new Pool({
  connectionString: pgConnectionString,
  ssl: isNeonDb ? { rejectUnauthorized: false } : undefined,
  connectionTimeoutMillis: 5000,
  idleTimeoutMillis: 10000,
  max: 5,
});

const CANONICAL_DEMO_PRINCIPALS: Record<
  PeerCoveRole,
  { userId: string; email: string; name: string }
> = {
  member: {
    userId: "usr-demo-member-01",
    email: "member@peercove.test",
    name: "Priya Sharma",
  },
  listener: {
    userId: "usr-demo-listener-01",
    email: "listener@peercove.test",
    name: "Aarav Patel",
  },
  "listener-supervisor": {
    userId: "usr-demo-supervisor-01",
    email: "supervisor@peercove.test",
    name: "Dr. Meera Nair",
  },
  "safety-operations": {
    userId: "usr-demo-safety-01",
    email: "safety@peercove.test",
    name: "Kavita Rao",
  },
  "platform-administrator": {
    userId: "usr-demo-admin-01",
    email: "admin@peercove.test",
    name: "Platform Admin",
  },
};

const KNOWN_EMAIL_TO_USER_ID: Record<string, string> = {
  "member@peercove.test": "usr-demo-member-01",
  "member@peercove.local": "usr-demo-member-01",
  "member@peercove.app": "usr-demo-member-01",
  "member@demo.com": "usr-demo-member-01",
  "member2@demo.com": "usr-demo-member-02",
  "listener@peercove.test": "usr-demo-listener-01",
  "listener@peercove.local": "usr-demo-listener-01",
  "listener@peercove.app": "usr-demo-listener-01",
  "listener@demo.com": "usr-demo-listener-01",
  "listener2@demo.com": "usr-demo-listener-02",
  "supervisor@peercove.test": "usr-demo-supervisor-01",
  "listener-supervisor@peercove.local": "usr-demo-supervisor-01",
  "supervisor@peercove.app": "usr-demo-supervisor-01",
  "supervisor@demo.com": "usr-demo-supervisor-01",
  "safety@peercove.test": "usr-demo-safety-01",
  "safety-operations@peercove.local": "usr-demo-safety-01",
  "safety@peercove.app": "usr-demo-safety-01",
  "safety@demo.com": "usr-demo-safety-01",
  "admin@peercove.test": "usr-demo-admin-01",
  "platform-administrator@peercove.local": "usr-demo-admin-01",
  "admin@peercove.app": "usr-demo-admin-01",
  "admin@demo.com": "usr-demo-admin-01",
};

function normalizeRole(raw: string): { dbRole: string; roleKey: PeerCoveRole } {
  const r = (raw || "member").trim().toLowerCase().replace(/[-_]/g, "");
  if (r.includes("supervisor")) {
    return { dbRole: "listener_supervisor", roleKey: "listener-supervisor" };
  }
  if (r.includes("safety")) {
    return { dbRole: "safety_operations_specialist", roleKey: "safety-operations" };
  }
  if (r.includes("admin")) {
    return { dbRole: "platform_administrator", roleKey: "platform-administrator" };
  }
  if (r.includes("listener")) {
    return { dbRole: "listener", roleKey: "listener" };
  }
  return { dbRole: "member", roleKey: "member" };
}

async function persistToPeerCoveDatabase(
  userId: string,
  name: string,
  dbRole: string,
  email: string
): Promise<void> {
  let client;
  try {
    client = await pgPool.connect();

    // 1. AppPrincipal (core user identity)
    await client.query(
      `INSERT INTO app_principals (user_id, account_state, created_at, updated_at)
       VALUES ($1, 'active', NOW(), NOW())
       ON CONFLICT (user_id) DO UPDATE SET account_state = 'active', updated_at = NOW();`,
      [userId]
    );

    // 2. MemberProfile (display name & eligibility)
    await client.query(
      `INSERT INTO member_profiles (user_id, display_name, eligibility_state, profile_state, created_at, updated_at)
       VALUES ($1, $2, 'eligible', 'active', NOW(), NOW())
       ON CONFLICT (user_id) DO UPDATE SET display_name = $2, eligibility_state = 'eligible', profile_state = 'active', updated_at = NOW();`,
      [userId, name]
    );

    // 3. RoleAssignment (assigned role, prevent duplicate active rows)
    await client.query(
      `INSERT INTO role_assignments (id, user_id, role_code, assignment_state, decision_reason, granted_at)
       SELECT gen_random_uuid(), $1, $2, 'active', 'User registration from PeerCove portal', NOW()
       WHERE NOT EXISTS (
         SELECT 1 FROM role_assignments WHERE user_id = $1 AND role_code = $2 AND assignment_state = 'active'
       );`,
      [userId, dbRole]
    );

    // 4. MemberPreference (defaults)
    await client.query(
      `INSERT INTO member_preferences (user_id, locale, timezone, preferred_languages, accessibility, communication, support_preferences, updated_at)
       VALUES ($1, 'en', 'UTC', ARRAY['en'], '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, NOW())
       ON CONFLICT (user_id) DO NOTHING;`,
      [userId]
    );

    // 4b. If logging in as a peer listener, ensure listener_profiles row exists
    if (dbRole === "listener") {
      try {
        await client.query(
          `INSERT INTO listener_profiles (id, user_id, application_state, eligibility_state, capacity_limit, profile_languages, created_at, updated_at)
           SELECT gen_random_uuid(), $1, 'approved', 'eligible', 3, ARRAY['English', 'Hindi'], NOW(), NOW()
           WHERE NOT EXISTS (SELECT 1 FROM listener_profiles WHERE user_id = $1);`,
          [userId]
        );
      } catch {
        // Optional listener table check
      }
    }

    // 5. Optionally sync to iam."user" if the IAM schema exists
    try {
      await client.query(
        `INSERT INTO iam."user" (id, name, email, "emailVerified", role, "createdAt", "updatedAt")
         VALUES ($1, $2, $3, true, $4, NOW(), NOW())
         ON CONFLICT (email) DO UPDATE SET name = $2, role = $4, "updatedAt" = NOW();`,
        [userId, name, email, dbRole]
      );
    } catch {
      // iam schema is optional
    }
  } catch (dbErr: any) {
    console.warn("[dev-login] DB write warning (database may be offline or syncing):", dbErr?.message || dbErr);
  } finally {
    if (client) {
      client.release();
    }
  }
}

async function mintIamDevSession(
  userId: string,
  email: string,
  name: string,
  dbRole: string
): Promise<{ issuedJwt: string; iamSetCookie: string | null }> {
  let issuedJwt = "dev-jwt-token";
  let iamSetCookie: string | null = null;
  try {
    const iamBase = (
      process.env.BETTER_AUTH_INTERNAL_URL ||
      process.env.BETTER_AUTH_URL ||
      "http://127.0.0.1:5001"
    ).replace("localhost", "127.0.0.1");
    const iamRes = await fetch(`${iamBase}/api/auth/dev-session`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: userId, email, name, role: dbRole }),
      signal: AbortSignal.timeout(10000),
    });
    if (iamRes.ok) {
      const iamData = await iamRes.json();
      if (typeof iamData?.token === "string" && iamData.token.includes(".")) {
        issuedJwt = iamData.token;
      }
      iamSetCookie = iamRes.headers.get("set-cookie");
    }
  } catch {
    // Graceful fallback if IAM service is momentarily offline
  }
  return { issuedJwt, iamSetCookie };
}

export async function POST(req: Request) {
  try {
    const body = await req.json().catch(() => ({}));
    const rawRole = (body.role || "member").toString();
    const { dbRole, roleKey } = normalizeRole(rawRole);
    const locale = (body.locale || "en").toString().trim().toLowerCase();

    const canonical = CANONICAL_DEMO_PRINCIPALS[roleKey];
    const email =
      typeof body.email === "string" && body.email.trim()
        ? body.email.trim().toLowerCase()
        : canonical.email;

    const userId =
      typeof body.userId === "string" && body.userId.trim()
        ? body.userId.trim()
        : KNOWN_EMAIL_TO_USER_ID[email] || canonical.userId;

    const name =
      typeof body.name === "string" && body.name.trim()
        ? body.name.trim()
        : email === canonical.email
          ? canonical.name
          : email.split("@")[0].replace(/[-_.]/g, " ").replace(/\b\w/g, (c: string) => c.toUpperCase());

    // Persist in PostgreSQL and mint Ed25519 JWT concurrently so Neon wakeup does not block IAM
    const [, { issuedJwt, iamSetCookie }] = await Promise.all([
      persistToPeerCoveDatabase(userId, name, dbRole, email).catch(() => {}),
      mintIamDevSession(userId, email, name, dbRole),
    ]);

    const defaultRedirect = `/peercove/${roleKey}`;
    let redirectPath = (
      typeof body.redirectUrl === "string" && body.redirectUrl
        ? body.redirectUrl
        : defaultRedirect
    ).replace(/^\/(?:en|hi|ta)(?:\/|$)/, "/");
    if (!redirectPath.startsWith("/")) redirectPath = `/${redirectPath}`;
    redirectPath = redirectPath.replace(/\/+/g, "/");
    const fullRedirectUrl = `/${locale}${redirectPath}`;

    const sessionData = {
      user: {
        id: userId,
        name,
        email,
        emailVerified: true,
        image: null,
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
        username: email.split("@")[0],
        displayUsername: name,
        twoFactorEnabled: false,
        role: roleKey,
        banned: false,
        banReason: null,
        banExpires: null,
      },
      session: {
        id: `sess-${roleKey}-${Date.now()}`,
        token: issuedJwt,
        expiresAt: new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toISOString(),
        createdAt: new Date().toISOString(),
        updatedAt: new Date().toISOString(),
        ipAddress: "127.0.0.1",
        userAgent: "Local Dev Browser",
        userId,
        activeOrganizationId: "org-default-01",
        activeTeamId: null,
        impersonatedBy: null,
        apps: ["peercove"],
        permissions: ["*"],
        organizations: [
          {
            id: "org-default-01",
            name: "PeerCove",
            slug: "peercove",
            logo: null,
          },
        ],
        activeOrganizationRoles: [roleKey],
        activeRoleId: `role-${roleKey}`,
        activeRole: roleKey,
        activeRoleRedirectUrl: redirectPath,
      },
    };

    const forwardedProto = req.headers
      .get("x-forwarded-proto")
      ?.split(",")[0]
      ?.trim()
      .toLowerCase();
    let requestIsHttps = false;
    try {
      requestIsHttps = new URL(req.url).protocol === "https:";
    } catch {
      requestIsHttps = false;
    }
    const isHttps = forwardedProto === "https" || requestIsHttps;

    const cookieOptions = {
      httpOnly: true,
      secure: isHttps,
      sameSite: "lax" as const,
      path: "/",
      maxAge: 7 * 24 * 60 * 60,
    };

    const cookieStore = await cookies();
    cookieStore.set("peercove_session", JSON.stringify(sessionData), cookieOptions);
    cookieStore.set("dev_token", issuedJwt, cookieOptions);
    cookieStore.set("activeRoleRedirectUrl", fullRedirectUrl, cookieOptions);

    const response = NextResponse.json({
      success: true,
      redirectUrl: fullRedirectUrl,
      jwtIssued: issuedJwt.includes("."),
      user: { id: userId, email, name, role: roleKey, dbRole },
    });
    response.cookies.set("peercove_session", JSON.stringify(sessionData), cookieOptions);
    response.cookies.set("dev_token", issuedJwt, cookieOptions);
    response.cookies.set("activeRoleRedirectUrl", fullRedirectUrl, cookieOptions);
    if (iamSetCookie) {
      response.headers.append("Set-Cookie", iamSetCookie);
    }
    return response;
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : "Failed to create session";
    console.error("[dev-login] Error:", message);
    return NextResponse.json({ error: message }, { status: 500 });
  }
}
