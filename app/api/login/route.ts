import { NextResponse } from "next/server";
import { resolveRedirectBase } from "@/lib/login-redirect";

export const dynamic = "force-dynamic";

const PASSWORD = process.env.DASHBOARD_PASSWORD || "";

export async function POST(req: Request) {
  // Local/dev requests stay on their request origin; deployed prod keeps DASHBOARD_URL.
  const base = resolveRedirectBase(
    req.url,
    req.headers.get("host"),
    process.env.DASHBOARD_URL
  );
  const formData = await req.formData().catch(() => null);
  const password = formData?.get("password") || new URL(req.url).searchParams.get("password");
  if (!PASSWORD) {
    return NextResponse.redirect(new URL("/", base));
  }
  if (password === PASSWORD) {
    const res = NextResponse.redirect(new URL("/", base));
    res.cookies.set("td-session", `td-${PASSWORD.length}-${PASSWORD.slice(0, 4)}`, {
      httpOnly: true,
      sameSite: "lax",
      maxAge: 60 * 60 * 24 * 30, // 30 days
      path: "/",
    });
    return res;
  }
  const redirect = new URL("/login?error=1", base);
  return NextResponse.redirect(redirect);
}
