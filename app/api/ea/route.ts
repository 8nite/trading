import { NextResponse } from "next/server";
import { createHash } from "crypto";
import { readFileSync } from "fs";
import { join } from "path";

export const dynamic = "force-dynamic";

// Serves the current SignalTrader.mq4 source to the Windows auto-deploy
// watcher on the MT4 terminal PC (token-gated via middleware API_KEY_PATHS).
// Version is parsed from `string EA_VERSION = "x"` in the source itself.
function loadEA() {
  const src = readFileSync(join(process.cwd(), "ea", "SignalTrader.mq4"), "utf8");
  const m = src.match(/string\s+EA_VERSION\s*=\s*"([^"]+)"/);
  const version = m ? m[1] : "unknown";
  const sha256 = createHash("sha256").update(src).digest("hex");
  return { version, sha256, bytes: Buffer.byteLength(src, "utf8"), source: src };
}

export async function GET() {
  try {
    return NextResponse.json({ success: true, ea: loadEA() });
  } catch {
    return NextResponse.json({ success: false, error: "ea source missing" }, { status: 500 });
  }
}
