// Relay connectivity probe (open, no key): lets the EA distinguish
// box-level connectivity failure from authed-POST failure.
// GET /api/relay/ping -> {"success":true,"code":200,"time":"...","relay":"v2"}

import { NextResponse } from "next/server";

export async function GET() {
  return NextResponse.json({
    success: true,
    code: 200,
    time: new Date().toISOString(),
    relay: "v2",
  });
}
