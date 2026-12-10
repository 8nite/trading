import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

const PASSWORD = process.env.DASHBOARD_PASSWORD || "";

// Routes that bypass password auth (machine-to-machine)
const PUBLIC_PATHS = [
  "/api/health",
  "/api/ingest/",
  "/api/alerts/",
  "/api/ai-team/approvals",
  "/api/ai-team/executions",
];

// Routes that accept an API key in lieu of a session (host AI-team precheck
// + LLM decision jobs read market/exposure/quality/actions with the INGEST key)
const API_KEY_PATHS = ["/api/quality", "/api/actions", "/api/market", "/api/exposure", "/api/social/summary", "/api/opportunities", "/api/ea", "/api/ai-team/decisions"];
const API_KEYS = [process.env.ALERTS_API_KEY, process.env.INGEST_API_KEY].filter(Boolean);

export function middleware(req: NextRequest) {
  if (!PASSWORD) return NextResponse.next(); // auth disabled
  const { pathname } = req.nextUrl;

  // Public API routes
  if (PUBLIC_PATHS.some((p) => pathname.startsWith(p))) {
    return NextResponse.next();
  }

  // Key-gated API routes (x-api-key header or ?key=)
  if (API_KEY_PATHS.some((p) => pathname.startsWith(p)) && API_KEYS.length) {
    const key = req.headers.get("x-api-key") || req.nextUrl.searchParams.get("key") || "";
    if (API_KEYS.includes(key)) {
      return NextResponse.next();
    }
    // /api/ea additionally accepts the signal-api key: it is already on the
    // terminal PC (EA input), so the watcher needs no new secret. Read-only.
    if (pathname.startsWith("/api/ea") && process.env.SIGNAL_API_KEY && key === process.env.SIGNAL_API_KEY) {
      return NextResponse.next();
    }
  }

  // Check session cookie
  const session = req.cookies.get("td-session")?.value;
  if (session === validSessionValue()) {
    return NextResponse.next();
  }

  // Login form submission
  if (req.method === "POST" && pathname === "/api/login") {
    return NextResponse.next();
  }

  // API callers get JSON 401, not the login HTML page (a redirect-follow
  // turns a JSON-expecting client into a silent parse failure).
  if (pathname.startsWith("/api/")) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }

  // Redirect to login page
  const loginUrl = new URL("/login", req.url);
  return NextResponse.redirect(loginUrl);
}

function validSessionValue(): string {
  // Simple deterministic value derived from the password (not crypto, just a session marker)
  return `td-${PASSWORD.length}-${PASSWORD.slice(0, 4)}`;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|login).*)"],
};
