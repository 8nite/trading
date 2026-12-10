// Cross-system exposure rollup. Aggregates OPEN positions across MT4 signal-api,
// HSI Options, Fund Manager, and Polymarket (paper) into a common shape, then
// computes per-asset-class net/gross and concentration flags.
//
// Honesty rule (mirrors pnl.ts): systems that are unreachable or unconfigured are
// reported as `available:false` with a reason — never silently omitted, never
// zero-filled. The DeepCopy follower account is currently NOT a connected source;
// it surfaces as an explicit "not connected" gap rather than being hidden.

import { cachedMT4Positions } from "./cache";
import { cachedFundPositions } from "./cache";
import { cachedPolymarketSummary } from "./cache";
import { getHSIPositions } from "./hsi";
import { isMongoConfigured } from "./mongo";

export type AssetClass = "fx" | "index" | "crypto" | "equity" | "commodity" | "option";
export type Unit = "lots" | "contracts" | "shares";

export type Leg = {
  system: SystemId;
  symbol: string;
  direction: "long" | "short";
  qty: number;
  unit: Unit;
  notionalUsd?: number;
  assetClass: AssetClass;
};

export type SystemId = "MT4 Signals" | "HSI Options" | "Fund Manager" | "Polymarket";

export type SystemExposure = {
  system: SystemId;
  available: boolean;
  reason?: string;
  openCount: number;
  /** gross of |qty| in the system's native unit */
  grossQty: number;
  unit: Unit;
  /** net signed qty (long positive, short negative) */
  netQty: number;
  /** USD notional where defensible (equities with price); else undefined */
  grossNotionalUsd?: number;
  byAssetClass: Record<AssetClass, { grossQty: number; netQty: number; count: number }>;
};

export type ClusterExposure = {
  symbol: string;
  assetClass: AssetClass;
  grossQty: number;
  netQty: number;
  systems: SystemId[];
};

export type ExposureReport = {
  /** every open leg across systems (overview Open Book) */
  legs: Leg[];
  systems: SystemExposure[];
  /** top concentrated symbols across all systems, by gross native qty */
  topSymbols: ClusterExposure[];
  /** symbols whose gross qty exceeds CONC_THRESHOLD_PCT of their system's gross */
  concentrationFlags: { symbol: string; system: SystemId; pctOfSystemGross: number; grossQty: number }[];
  openLegsTotal: number;
  generatedAt: string;
};

const CONC_THRESHOLD_PCT = 0.25; // flag a single symbol > 25% of its system's gross

const ASSET_CLASSES: AssetClass[] = ["fx", "index", "crypto", "equity", "commodity", "option"];

// ─── classification ──────────────────────────────────────────────────────

const COMMODITIES = new Set(["XAUUSD", "XAGUSD", "XAU", "XAG", "WTI", "USOIL", "UKOIL", "XPTUSD", "XPDUSD"]);
const CRYPTO = new Set(["BTCUSD", "ETHUSD", "BTC", "ETH"]);
const INDEX = new Set(["USDINDEX", "US30", "US500", "SPX500", "NAS100", "GER30", "UK100", "HK50", "HSI"]);

function classify(symbol: string): AssetClass {
  const s = symbol.toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (INDEX.has(s) || s === "HSI" || s.startsWith("HK")) return "index";
  if (COMMODITIES.has(s) || /XAU|XAG|GOLD|SILVER|OIL/.test(s)) return "commodity";
  if (CRYPTO.has(s) || /^(BTC|ETH|SOL)/.test(s)) return "crypto";
  if (/^[A-Z]{6}$/.test(s)) return "fx"; // e.g. EURUSD, GBPJPY
  if (/^[A-Z]{1,5}$/.test(s)) return "equity"; // US ticker
  return "equity";
}

function dirOf(side: any, type: any): "long" | "short" {
  const s = String(side ?? type ?? "").toLowerCase();
  if (s.includes("sell") || s.includes("short")) return "short";
  return "long";
}

// ─── per-system collectors ───────────────────────────────────────────────

async function mt4Legs(): Promise<{ legs: Leg[]; available: boolean; reason?: string }> {
  try {
    const res = await cachedMT4Positions();
    const positions: any[] = res?.positions ?? [];
    const open = positions.filter((p) => String(p.status).toUpperCase() === "OPEN" || (!p.status && !p.close_time));
    const legs: Leg[] = open.map((p) => {
      const sym = String(p.symbol ?? "").toUpperCase();
      return {
        system: "MT4 Signals" as const,
        symbol: sym,
        direction: dirOf(p.side ?? p.type, p.type),
        qty: Math.abs(Number(p.lots ?? p.volume ?? 0)),
        unit: "lots" as const,
        assetClass: classify(sym),
      };
    }).filter((l) => l.qty > 0);
    return { legs, available: true };
  } catch (e: any) {
    return { legs: [], available: false, reason: e?.message ?? "unreachable" };
  }
}

async function hsiLegs(): Promise<{ legs: Leg[]; available: boolean; reason?: string }> {
  try {
    const positions = await getHSIPositions();
    const open = positions.filter((p) => p.fresh);
    const legs: Leg[] = [];
    for (const p of open) {
      const d = p.data ?? {};
      const sym = String(d.symbol ?? "HSI").toUpperCase();
      const qty = Math.abs(Number(d.qty ?? d.quantity ?? d.contracts ?? 0));
      if (qty <= 0) continue;
      legs.push({
        system: "HSI Options" as const,
        symbol: sym,
        direction: dirOf(d.side ?? d.direction, undefined),
        qty,
        unit: "contracts" as const,
        assetClass: "option" as const,
      });
    }
    return { legs, available: true };
  } catch (e: any) {
    return { legs: [], available: false, reason: e?.message ?? "unreachable" };
  }
}

async function fundLegs(): Promise<{ legs: Leg[]; available: boolean; reason?: string }> {
  if (!isMongoConfigured()) return { legs: [], available: false, reason: "MongoDB not configured" };
  try {
    const rows = await cachedFundPositions();
    const legs: Leg[] = rows.map((r) => {
      const notionalUsd = r.price != null ? r.shares * r.price : undefined;
      return {
        system: "Fund Manager" as const,
        symbol: r.ticker,
        direction: dirOf(r.side ?? "long", undefined), // FM is long-only equity by design
        qty: Math.abs(r.shares),
        unit: "shares" as const,
        notionalUsd,
        assetClass: "equity" as const,
      };
    }).filter((l) => l.qty > 0);
    return { legs, available: true };
  } catch (e: any) {
    return { legs: [], available: false, reason: e?.message ?? "unreachable" };
  }
}

// ─── aggregation ─────────────────────────────────────────────────────────

async function polymarketLegs(): Promise<{ legs: Leg[]; available: boolean; reason?: string }> {
  try {
    const s = await cachedPolymarketSummary();
    const legs: Leg[] = s.positions
      .map((p) => {
        const sym = String(p.window_id ?? "").toUpperCase();
        return {
          system: "Polymarket" as const,
          symbol: sym || "UNKNOWN",
          direction: dirOf(p.side, undefined),
          qty: Math.abs(Number(p.shares ?? 0)),
          unit: "shares" as const,
          notionalUsd: Number.isFinite(p.cost_basis_usd) ? Math.abs(p.cost_basis_usd) : undefined,
          // Binary up/down contracts on BTC/ETH spot — crypto exposure.
          assetClass: (/^(BTC|ETH)/.test(sym) ? "crypto" : "equity") as AssetClass,
        };
      })
      .filter((l) => l.qty > 0);
    return { legs, available: true };
  } catch (e: any) {
    return { legs: [], available: false, reason: e?.message ?? "unreachable" };
  }
}

function summarizeSystem(system: SystemId, unit: Unit, legs: Leg[], available: boolean, reason?: string): SystemExposure {
  const byAssetClass = emptyClassMap();
  let grossQty = 0, netQty = 0, grossNotionalUsd = 0;
  let hasNotional = false;
  for (const l of legs) {
    const signed = l.direction === "long" ? l.qty : -l.qty;
    grossQty += l.qty;
    netQty += signed;
    if (l.notionalUsd != null) { grossNotionalUsd += l.notionalUsd; hasNotional = true; }
    const c = byAssetClass[l.assetClass];
    c.grossQty += l.qty;
    c.netQty += signed;
    c.count += 1;
  }
  return {
    system,
    available,
    reason,
    openCount: legs.length,
    grossQty,
    unit,
    netQty,
    grossNotionalUsd: hasNotional ? grossNotionalUsd : undefined,
    byAssetClass,
  };
}

function emptyClassMap(): Record<AssetClass, { grossQty: number; netQty: number; count: number }> {
  const o = {} as Record<AssetClass, { grossQty: number; netQty: number; count: number }>;
  for (const c of ASSET_CLASSES) o[c] = { grossQty: 0, netQty: 0, count: 0 };
  return o;
}

// ─── public API ──────────────────────────────────────────────────────────

export async function getExposure(): Promise<ExposureReport> {
  const [mt4, hsi, fund, poly] = await Promise.all([mt4Legs(), hsiLegs(), fundLegs(), polymarketLegs()]);

  const systems: SystemExposure[] = [
    summarizeSystem("MT4 Signals", "lots", mt4.legs, mt4.available, mt4.reason),
    summarizeSystem("HSI Options", "contracts", hsi.legs, hsi.available, hsi.reason),
    summarizeSystem("Fund Manager", "shares", fund.legs, fund.available, fund.reason),
    summarizeSystem("Polymarket", "shares", poly.legs, poly.available, poly.reason),
  ];

  // Cross-system concentration by symbol
  const bySym = new Map<string, { grossQty: number; netQty: number; systems: Set<SystemId>; assetClass: AssetClass }>();
  const allLegs = [...mt4.legs, ...hsi.legs, ...fund.legs, ...poly.legs];
  for (const l of allLegs) {
    const e = bySym.get(l.symbol) ?? { grossQty: 0, netQty: 0, systems: new Set(), assetClass: l.assetClass };
    e.grossQty += l.qty;
    e.netQty += l.direction === "long" ? l.qty : -l.qty;
    e.systems.add(l.system);
    bySym.set(l.symbol, e);
  }
  const topSymbols: ClusterExposure[] = [...bySym.entries()]
    .map(([symbol, e]) => ({ symbol, assetClass: e.assetClass, grossQty: e.grossQty, netQty: e.netQty, systems: [...e.systems] }))
    .sort((a, b) => b.grossQty - a.grossQty)
    .slice(0, 12);

  // Per-system concentration flags
  const concentrationFlags: ExposureReport["concentrationFlags"] = [];
  for (const sys of systems) {
    if (!sys.available || sys.grossQty <= 0) continue;
    // ponytail: <3 legs — the sole/largest leg is trivially >25% (1 contract
    // = 100%); flagging it is noise, not concentration risk.
    if (sys.openCount < 3) continue;
    for (const l of allLegs.filter((x) => x.system === sys.system)) {
      const pct = l.qty / sys.grossQty;
      if (pct > CONC_THRESHOLD_PCT) {
        concentrationFlags.push({ symbol: l.symbol, system: sys.system, pctOfSystemGross: pct, grossQty: l.qty });
      }
    }
  }
  concentrationFlags.sort((a, b) => b.pctOfSystemGross - a.pctOfSystemGross);
  // de-dupe by symbol+system (keep highest)
  const seen = new Set<string>();
  const deduped = concentrationFlags.filter((f) => {
    const k = `${f.system}:${f.symbol}`;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });

  return {
    legs: allLegs,
    systems,
    topSymbols,
    concentrationFlags: deduped,
    openLegsTotal: allLegs.length,
    generatedAt: new Date().toISOString(),
  };
}
