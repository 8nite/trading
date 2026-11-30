// SPX (S&P 500) historical data from Yahoo Finance.
// Used for benchmark comparison against portfolio equity curve.

export type SpxPoint = { date: string; close: number };

export async function getSpxHistory(days = 30): Promise<SpxPoint[]> {
  // Period-based (not `range=`) so any window — including since-inception —
  // returns daily bars without Yahoo range-bucket surprises.
  const now = Math.floor(Date.now() / 1000);
  const period1 = now - Math.max(1, Math.ceil(days)) * 86400;
  const url = `https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?period1=${period1}&period2=${now}&interval=1d`;
  let res: Response;
  try {
    res = await fetch(url, {
      headers: { "User-Agent": "Mozilla/5.0" },
      next: { revalidate: 3600 },
      // Yahoo throttles/stalls; fail fast so the page renders an explicit
      // "benchmark unavailable" state instead of hanging the whole render.
      signal: AbortSignal.timeout(8000),
    });
  } catch {
    return [];
  }
  if (!res.ok) return [];
  const json = await res.json();
  const result = json?.chart?.result?.[0];
  if (!result) return [];
  const timestamps: number[] = result.timestamp ?? [];
  const closes: number[] = result.indicators?.quote?.[0]?.close ?? [];
  const out: SpxPoint[] = [];
  for (let i = 0; i < timestamps.length; i++) {
    if (closes[i] == null || !isFinite(closes[i])) continue;
    out.push({
      date: new Date(timestamps[i] * 1000).toISOString().slice(0, 10),
      close: closes[i],
    });
  }
  return out;
}
