// Alert evaluator — DAILY per-system digest to Telegram.
// Called by /api/alerts/evaluate (k8s CronJob every 5 min). The frequent
// schedule keeps /api/actions + the overview panel fresh; Telegram sends are
// gated to at most ONE summary message per system per ET calendar day,
// at/after ALERT_DIGEST_HOUR_ET (default 18 — after FM close + HSI close).
// Full item detail stays in the dashboard — Telegram carries summary only.

import { getActionItems, type ActionItem } from "./actions";
import { isMongoConfigured, getDb } from "./mongo";
import { getFiringCalendar } from "./watch-calendar";

const TELEGRAM_TOKEN = process.env.TELEGRAM_BOT_TOKEN || "";
const TELEGRAM_CHAT = process.env.TELEGRAM_CHAT_ID || "";
// Earliest ET hour at which today's digest may send. Earlier evaluations
// accumulate silently so late-day criticals are included in the one message.
const DIGEST_HOUR_ET = Number(process.env.ALERT_DIGEST_HOUR_ET || "18");
const DIGEST_ENABLED = process.env.ALERT_DIGEST_ENABLED !== "0";
const MAX_LINES_PER_DIGEST = 10;
// Per-item re-fire cooldown (hours) + per-system daily item budget. Both bound
// Telegram-adjacent noise without touching the digest contract (one summary
// per system per ET day at/after DIGEST_HOUR_ET).
export const ALERT_KEY_COOLDOWN_H = Number(process.env.ALERT_KEY_COOLDOWN_H || "6");
export const ALERT_DAILY_BUDGET = Number(process.env.ALERT_DAILY_BUDGET || "6");

export type AlertResult = {
  evaluated: number;
  sent: number;
  suppressed: number;
  errors: string[];
  sentItems: { id: string; title: string }[];
  /** Systems with unsent items held for the digest hour. */
  pending?: string[];
};

export async function evaluateAlerts(now = new Date()): Promise<AlertResult> {
  const items = await getActionItems();
  const actionable = items.filter((i) => i.severity === "critical" || i.severity === "warning");
  const result: AlertResult = { evaluated: actionable.length, sent: 0, suppressed: 0, errors: [], sentItems: [] };

  if (actionable.length === 0) return result;

  if (!TELEGRAM_TOKEN || !TELEGRAM_CHAT) {
    result.errors.push("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set — alerts evaluated but not sent");
    return result;
  }
  if (!DIGEST_ENABLED) {
    result.suppressed = actionable.length;
    return result;
  }

  const { date, hour } = etParts(now);

  // Per-item cooldown: drop keys that fired within ALERT_KEY_COOLDOWN_H.
  // Fingerprints are date-scoped, so also check the previous ET date to
  // cover cross-midnight cooldown windows.
  const fresh = await filterByCooldown(actionable, date, now);
  result.suppressed += actionable.length - fresh.length;

  const bySystem = groupBySystem(fresh);

  // Calendar notes ride along in pending[] only — never a new Telegram send.
  const calFiring = getFiringCalendar(now).map((e) => `Calendar:${e.label}`);
  const withCalendar = (list: string[]): string[] => {
    for (const c of calFiring) if (!list.includes(c)) list.push(c);
    return list;
  };

  // Before the digest hour: hold everything so the single message of the
  // day covers the full session (no morning partial that hides evening issues).
  if (hour < DIGEST_HOUR_ET) {
    result.suppressed += fresh.length;
    result.pending = withCalendar([...bySystem.keys()]);
    return result;
  }

  const sentToday = await getDigestsSent(date, [...bySystem.keys()]);
  const budget = ALERT_DAILY_BUDGET;

  for (const [system, sysItems] of bySystem) {
    if (sentToday.has(system)) {
      result.suppressed += sysItems.length;
      continue;
    }
    // Per-system daily budget, critical-first order preserved by groupBySystem.
    const capped = Number.isFinite(budget) && budget >= 0 ? sysItems.slice(0, Math.floor(budget)) : sysItems;
    result.suppressed += sysItems.length - capped.length;
    if (capped.length === 0) continue;
    const ok = await sendDigest(system, date, capped);
    if (ok) {
      result.sent++;
      result.sentItems.push({ id: digestFingerprint(system, date), title: `${system} daily summary (${capped.length} item${capped.length === 1 ? "" : "s"})` });
      await recordDigest(system, date, capped);
    } else {
      result.errors.push(`Failed to send digest: ${system}`);
    }
  }

  if (calFiring.length > 0) result.pending = withCalendar(result.pending ?? []);
  return result;
}

/** ET calendar date (YYYY-MM-DD) + hour for digest gating. */
export function etParts(d: Date): { date: string; hour: number } {
  const fmt = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    hour12: false,
  });
  const parts = Object.fromEntries(fmt.formatToParts(d).map((p) => [p.type, p.value]));
  return { date: `${parts.year}-${parts.month}-${parts.day}`, hour: Number(parts.hour) };
}

/** Detectors use short names ("MT4") while health/quality use display
 * labels ("MT4 Signals") — canonicalize so each subsystem gets ONE digest. */
export function canonicalSystem(system: string): string {
  const s = system.toLowerCase();
  if (s === "mt4 signals" || s === "mt4") return "MT4";
  if (s === "hsi options" || s === "hsi") return "HSI";
  if (s === "social signals" || s === "social sentiment" || s === "social") return "Social";
  if (s === "stocks (us)" || s === "stocks") return "Stocks";
  return system;
}

export function groupBySystem(items: ActionItem[]): Map<string, ActionItem[]> {
  const out = new Map<string, ActionItem[]>();
  for (const item of items) {
    const key = canonicalSystem(item.system);
    const list = out.get(key) ?? [];
    list.push(item);
    out.set(key, list);
  }
  const rank = { critical: 0, warning: 1, info: 2 } as const;
  for (const list of out.values()) list.sort((a, b) => rank[a.severity] - rank[b.severity]);
  return out;
}

export function digestFingerprint(system: string, etDate: string): string {
  return `digest:${system}:${etDate}`;
}

/** Per-item cooldown fingerprint: one fire per key per ET date. */
export function keyFingerprint(id: string, etDate: string): string {
  return `key:${id}:${etDate}`;
}

/** Pure cooldown split: ids in `firedIds` are dropped. Exported for tests. */
export function applyCooldownFilter(items: ActionItem[], firedIds: Set<string>): ActionItem[] {
  if (firedIds.size === 0) return items;
  return items.filter((i) => !firedIds.has(i.id));
}

/** Ids whose key fingerprint fired within ALERT_KEY_COOLDOWN_H (this + prev ET date). */
async function getCooldownFiredIds(itemIds: string[], etDate: string, prevDate: string, now: Date): Promise<Set<string>> {
  const out = new Set<string>();
  if (!isMongoConfigured() || itemIds.length === 0) return out;
  const cooldownH = ALERT_KEY_COOLDOWN_H;
  if (!Number.isFinite(cooldownH) || cooldownH <= 0) return out;
  try {
    const fps = [...itemIds.map((id) => keyFingerprint(id, etDate)), ...itemIds.map((id) => keyFingerprint(id, prevDate))];
    const db = await getDb();
    const rows = await db.collection("alerts_sent")
      .find({ fingerprint: { $in: fps } })
      .project({ fingerprint: 1, sentAt: 1 })
      .toArray();
    const cutoff = now.getTime() - cooldownH * 3_600_000;
    for (const r of rows) {
      const t = new Date(r.sentAt).getTime();
      if (!Number.isFinite(t) || t < cutoff) continue;
      const id = String(r.fingerprint).split(":").slice(1, -1).join(":") || String(r.fingerprint).split(":")[1];
      if (id) out.add(id);
    }
  } catch { /* best-effort: no filtering on error */ }
  return out;
}

async function filterByCooldown(items: ActionItem[], etDate: string, now: Date): Promise<ActionItem[]> {
  const prevDate = etParts(new Date(now.getTime() - 86_400_000)).date;
  const fired = await getCooldownFiredIds(items.map((i) => i.id), etDate, prevDate, now);
  return applyCooldownFilter(items, fired);
}

/** Summary-only text: counts + one line per item, no detail blob. */
export function buildDigestText(system: string, etDate: string, items: ActionItem[]): string {
  const crit = items.filter((i) => i.severity === "critical").length;
  const warn = items.length - crit;
  const lines = [
    `📋 <b>${escapeHtml(system)} — daily summary</b> (${etDate} ET)`,
    `🔴 ${crit} critical · 🟡 ${warn} warning — detail in dashboard`,
  ];
  for (const item of items.slice(0, MAX_LINES_PER_DIGEST)) {
    const icon = item.severity === "critical" ? "🔴" : "🟡";
    lines.push(`${icon} ${escapeHtml(item.title)}`);
  }
  if (items.length > MAX_LINES_PER_DIGEST) lines.push(`… +${items.length - MAX_LINES_PER_DIGEST} more in dashboard`);
  lines.push(`<a href="${process.env.DASHBOARD_URL || "https://trading-dashboard.nexvision.cc"}/">Open dashboard →</a>`);
  return lines.join("\n");
}

async function getDigestsSent(etDate: string, systems: string[]): Promise<Set<string>> {
  if (!isMongoConfigured()) return new Set();
  try {
    const db = await getDb();
    const rows = await db.collection("alerts_sent")
      .find({ fingerprint: { $in: systems.map((s) => digestFingerprint(s, etDate)) } })
      .project({ fingerprint: 1 })
      .toArray();
    const out = new Set<string>();
    for (const r of rows) {
      const sys = String(r.fingerprint).split(":")[1];
      if (sys) out.add(sys);
    }
    return out;
  } catch {
    return new Set();
  }
}

async function recordDigest(system: string, etDate: string, items: ActionItem[]) {
  if (!isMongoConfigured()) return;
  try {
    const db = await getDb();
    await db.collection("alerts_sent").insertOne({
      fingerprint: digestFingerprint(system, etDate),
      severity: items.some((i) => i.severity === "critical") ? "critical" : "warning",
      title: `${system} daily summary (${items.length} items)`,
      system,
      itemIds: items.map((i) => i.id),
      sentAt: new Date(),
    });
    // Per-item key fingerprints for the cooldown guard — best-effort.
    try {
      const keys = items.map((i) => ({
        fingerprint: keyFingerprint(i.id, etDate),
        severity: i.severity,
        title: i.title,
        system,
        itemId: i.id,
        sentAt: new Date(),
      }));
      if (keys.length > 0) await db.collection("alerts_sent").insertMany(keys, { ordered: false });
    } catch { /* best-effort */ }
  } catch { /* best-effort */ }
}

async function sendDigest(system: string, etDate: string, items: ActionItem[]): Promise<boolean> {
  const text = buildDigestText(system, etDate, items);
  try {
    const res = await fetch(`https://api.telegram.org/bot${TELEGRAM_TOKEN}/sendMessage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: TELEGRAM_CHAT, text, parse_mode: "HTML", disable_web_page_preview: true }),
      signal: AbortSignal.timeout(10000),
    });
    return res.ok;
  } catch {
    return false;
  }
}

function escapeHtml(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
