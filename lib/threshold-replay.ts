// Walk-forward threshold replay (Phil-inspired oversight port). Pure TS, no deps.
//
// scoreThresholds() sorts rows by ts, splits into `folds` chronological chunks,
// treats fold 0 as train-only (never scored), and aggregates metrics over the
// held-out tail. Per floor: bets = held-out rows with p >= floor.
//   winRate   = wins / nBets (0 when no bets)
//   brierDelta = baseline(0.5) brier − agent brier over bets (positive = agent better)
//   cwReturn  = (winRate − 0.5) − SE, SE = sqrt(wr·(1−wr)/nBets) — a
//               conservative edge proxy: raw edge over a coin flip minus 1 std err.

export type ReplayRow = { ts: string | number | Date; p: number; win: number | boolean };
export type FloorResult = {
  floor: number;
  nBets: number;
  wins: number;
  winRate: number;
  brierDelta: number;
  cwReturn: number;
};

export function scoreThresholds(rows: ReplayRow[], floors: number[], folds = 5): FloorResult[] {
  const zero = (floor: number): FloorResult => ({ floor, nBets: 0, wins: 0, winRate: 0, brierDelta: 0, cwReturn: -0.5 });
  if (!Array.isArray(rows) || rows.length === 0 || !Array.isArray(floors) || floors.length === 0) {
    return (floors ?? []).map((f) => zero(Number(f)));
  }
  const nFolds = Math.max(2, Math.floor(Number(folds) || 5));
  const clean = rows.flatMap((r) => {
    const t = r?.ts instanceof Date ? r.ts.getTime() : new Date(r?.ts as any).getTime();
    const p = Number((r as any)?.p);
    if (!Number.isFinite(t) || !Number.isFinite(p)) return [];
    const w = (r as any)?.win === true || Number((r as any)?.win) === 1 ? 1 : 0;
    return [{ t, p, win: w }];
  }).sort((a, b) => a.t - b.t);
  if (clean.length === 0) return floors.map((f) => zero(Number(f)));
  const chunk = Math.ceil(clean.length / nFolds);
  const held = clean.length > chunk ? clean.slice(chunk) : clean; // fold 0 train-only
  return floors.map((floorRaw) => {
    const floor = Number(floorRaw);
    const bets = held.filter((r) => r.p >= floor);
    const nBets = bets.length;
    if (nBets === 0) return { floor, nBets: 0, wins: 0, winRate: 0, brierDelta: 0, cwReturn: -0.5 };
    const wins = bets.filter((r) => r.win === 1).length;
    const winRate = wins / nBets;
    let agent = 0;
    let base = 0;
    for (const r of bets) {
      agent += (r.p - r.win) ** 2;
      base += (0.5 - r.win) ** 2;
    }
    agent /= nBets;
    base /= nBets;
    const brierDelta = base - agent;
    const se = Math.sqrt((winRate * (1 - winRate)) / nBets);
    const cwReturn = (winRate - 0.5) - se;
    return { floor, nBets, wins, winRate, brierDelta, cwReturn };
  });
}
