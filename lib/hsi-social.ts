// HSI HK social (guba lexicon sentiment) — populated by scripts/pull-hsi-social.py
// via POST /api/ingest/hsi-social. Kept separate from lib/social.ts (StockTwits)
// because the sentiment model differs (lexicon vs native labels).

import { getDb } from "./mongo";

export type HsiSocialTicker = {
  symbol: string;
  name: string | null;
  msgs: number;
  bull: number;
  bear: number;
  neutral: number;
  polarity: number | null;
  volumeChange: number | null;
  svc: number | null;
  spike: boolean;
  crowd: boolean;
  engagement: number | null;
  sources: string[];
};

export type HsiSocialSummary = {
  asOf: string | null;
  tickers: HsiSocialTicker[];
  meta: { universe: number; sources: string[]; errors: string[] };
};

export async function getHsiSocialSummary(): Promise<HsiSocialSummary | null> {
  const db = await getDb();
  const snap = await db.collection("hsi_social_snapshot").find({ _id: "latest" as any }).limit(1).next().catch(() => null);
  if (!snap) return null;
  return {
    asOf: snap.asOf ?? null,
    tickers: Array.isArray(snap.tickers) ? snap.tickers : [],
    meta: snap.meta ?? { universe: 0, sources: [], errors: [] },
  };
}

export async function getHsiSocialHistory(symbol: string, days = 21) {
  const db = await getDb();
  const cutoff = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  const rows = await db
    .collection("hsi_social_daily")
    .find({ symbol, date: { $gte: cutoff } })
    .sort({ date: 1 })
    .toArray()
    .catch(() => []);
  return rows.map((r) => ({
    date: r.date,
    msgs: r.msgs ?? 0,
    polarity: r.polarity ?? null,
    svc: r.svc ?? null,
    spike: !!r.spike,
  }));
}
