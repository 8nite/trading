import { getHSIDecisions, getHSITrades, getHSIIVHistory, getHSINewsSentiment } from "@/lib/hsi";
import type { HSIDecisionRow, HSIDayDecisions, HSISkipRow } from "@/lib/hsi";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Decision config (from upstream config/settings.yaml, variant v07x). Kept static
// here so the explainer renders even before any decision rows arrive; per-run
// weights from a decision row override these when present.
const DEFAULT_WEIGHTS: Record<string, number> = {
  model: 0.14, ta: 0.10, macro: 0.18, fundamental: 0.12,
  volatility: 0.10, flow: 0.06, news: 0.08, intermarket: 0.06,
  intraday: 0.10, futures: 0.16,
};
const CALL_THRESHOLD = 0.53;
const PUT_THRESHOLD = 0.47;
const SIGNAL_LABELS: Record<string, string> = {
  model: "ML model", ta: "Technical", macro: "Macro", fundamental: "Fundamental",
  volatility: "Volatility", flow: "Flow (P/C)", news: "News sentiment",
  intermarket: "Intermarket", intraday: "Intraday momentum", futures: "Futures gap/basis",
  econ_events: "Econ events",
};

function fmt(n: any, digits = 3): string {
  if (n == null || !isFinite(Number(n))) return "—";
  return Number(n).toFixed(digits);
}

function tsMs(ts: string): number {
  return Date.parse(ts);
}
function tsDiff(a: string, b: string): number {
  return Math.abs(tsMs(a) - tsMs(b));
}
function byTs(a: { ts: string }, b: { ts: string }): number {
  return a.ts < b.ts ? -1 : a.ts > b.ts ? 1 : 0;
}
function hhmm(ts: string): string {
  // journal ts is UTC ISO; show UTC HH:MM (HKEX runs are HKT but ts is UTC)
  const t = ts.includes("T") ? ts.split("T")[1] : ts;
  return t ? t.slice(0, 5) : "—";
}

type RunRow = {
  ts: string;
  direction?: string | null;
  final_prob?: number | null;
  confidence?: number | null;
  agreement?: string;
  outcome: string;
  reason_code?: string | null;
  detail?: string | null;
  hasDecision: boolean;
  decision?: HSIDecisionRow;
};

// One row per signal run. Decisions are canonical (always one per run after the
// upstream change); the matching skip (nearest within 180s, same run) is merged
// in as the outcome/reason. Falls back to skips alone for pre-upgrade days.
function buildRuns(day: HSIDayDecisions): RunRow[] {
  const decs = [...day.decisions].sort(byTs);
  if (decs.length) {
    const skips = [...day.skips].sort(byTs);
    let skipIdx = 0;
    return decs.map((d) => {
      // advance to first skip at/after this decision, within 180s
      while (skipIdx < skips.length && tsMs(skips[skipIdx].ts) < tsMs(d.ts) - 1000) skipIdx++;
      const cand = skipIdx < skips.length && tsDiff(skips[skipIdx].ts, d.ts) < 180_000 ? skips[skipIdx] : undefined;
      const outcome = cand?.reason_code ?? (d.trade_blocked ? "EVENT_BLOCK" : d.direction === "HOLD" ? "HOLD" : "signal");
      return {
        ts: d.ts,
        direction: d.direction,
        final_prob: d.final_prob,
        confidence: d.confidence,
        agreement: d.agreement,
        outcome,
        reason_code: cand?.reason_code ?? null,
        detail: cand?.detail ?? d.block_reason ?? null,
        hasDecision: true,
        decision: d,
      };
    });
  }
  return [...day.skips].sort(byTs).map((s) => ({
    ts: s.ts,
    direction: s.direction,
    final_prob: s.final_prob,
    confidence: s.confidence,
    outcome: s.reason_code ?? "skip",
    reason_code: s.reason_code ?? null,
    detail: s.detail ?? null,
    hasDecision: false,
  }));
}

function classifyDay(day: HSIDayDecisions, tradedDates: Set<string>): "traded" | "signal" | "none" {
  if (tradedDates.has(day.date)) return "traded";
  const hasSignal = day.decisions.some((d) => d.direction === "CALL" || d.direction === "PUT");
  const hasGated = day.skips.some((s) => s.reason_code && s.reason_code !== "NO_EDGE");
  return hasSignal || hasGated ? "signal" : "none";
}

function probClass(p: number | null | undefined): string {
  if (p == null || !isFinite(p)) return "";
  if (p >= CALL_THRESHOLD) return "up";
  if (p <= PUT_THRESHOLD) return "down";
  return "muted";
}

function dayUrl(date: string, ts?: string): string {
  const p = new URLSearchParams();
  p.set("date", date);
  if (ts) p.set("ts", ts);
  return `/hsi-options/decisions?${p.toString()}`;
}

export default async function HsiDecisionsPage({
  searchParams,
}: {
  searchParams?: { date?: string; ts?: string };
}) {
  const [daysData, tradesData, iv, sentiment] = await Promise.allSettled([
    getHSIDecisions({ days: 14 }),
    getHSITrades({ days: 14, limit: 200 }),
    getHSIIVHistory(300),
    getHSINewsSentiment(300),
  ]);

  const days = daysData.status === "fulfilled" ? daysData.value : [];
  const tradesByDay = tradesData.status === "fulfilled" ? tradesData.value : [];
  const ivRows = iv.status === "fulfilled" ? iv.value : [];
  const sentRows = sentiment.status === "fulfilled" ? sentiment.value : [];

  if (daysData.status === "rejected") {
    return (
      <div className="card p-3 border-down/40">
        <div className="text-down text-xs font-mono">{String((daysData as any).reason?.message)}</div>
      </div>
    );
  }

  const tradedDates = new Set(tradesByDay.filter((d) => d.trades.length > 0).map((d) => d.date));

  const validDate = /^\d{4}-\d{2}-\d{2}$/.test(searchParams?.date ?? "");
  const selected =
    (validDate && days.some((d) => d.date === searchParams!.date) ? searchParams!.date : undefined) ??
    (days.length > 0 ? days[0].date : new Date().toISOString().slice(0, 10));
  const selectedDay = days.find((d) => d.date === selected) ?? null;

  // weights: prefer a decision row's actual weights, else static defaults
  const weightsRow = days.flatMap((d) => d.decisions).find((d) => d.weights && Object.keys(d.weights).length);
  const weights = weightsRow?.weights ?? DEFAULT_WEIGHTS;

  const runs = selectedDay ? buildRuns(selectedDay) : [];
  const focusTs = searchParams?.ts;
  const focusRun = focusTs ? runs.find((r) => r.ts === focusTs) : undefined;

  // ── 14-day skip-reason rollup ──
  const rollup = new Map<string, { count: number; probSum: number; probN: number }>();
  for (const d of days) {
    for (const s of d.skips) {
      const rc = s.reason_code ?? "OTHER";
      const e = rollup.get(rc) ?? { count: 0, probSum: 0, probN: 0 };
      e.count++;
      if (s.final_prob != null && isFinite(s.final_prob)) { e.probSum += s.final_prob; e.probN++; }
      rollup.set(rc, e);
    }
  }

  // ── verdict for selected day ──
  const verdictText = computeVerdict(selectedDay, tradedDates.has(selected));

  // ── avg signal probs for the day (from decisions) ──
  const avgSignals = computeAvgSignals(selectedDay);

  return (
    <div>
      {/* Day strip */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Day</span>
          <span className="normal-case tracking-normal">decision outcome · last 14 days</span>
        </div>
        <div className="p-2 flex flex-wrap gap-1">
          {days.length === 0 && <div className="p-2 muted text-xs">no decision/skip journal recorded</div>}
          {days.map((d) => {
            const cls = classifyDay(d, tradedDates);
            const color = cls === "traded" ? "border-up" : cls === "signal" ? "border-warn" : "border-line-1";
            const dot = cls === "traded" ? "up" : cls === "signal" ? "warn" : "muted";
            const n = d.decisions.length || d.skips.length;
            return (
              <a
                key={d.date}
                href={dayUrl(d.date)}
                className={`px-2 py-1 rounded border text-xs font-mono ${
                  d.date === selected ? "border-fg-2 text-fg-0" : `${color} text-fg-1 hover:text-fg-0`
                }`}
                title={`${cls} · ${n} runs`}
              >
                <span className={dot}>{"\u25CF"}</span> {d.date.slice(5)} <span className="muted">{n}</span>
              </a>
            );
          })}
        </div>
        <div className="px-3 pb-2 text-xs muted">
          <span className="up">{"\u25CF"}</span> traded &nbsp;
          <span className="warn">{"\u25CF"}</span> signal fired (gated) &nbsp;
          <span className="muted">{"\u25CF"}</span> no action
        </div>
      </div>

      {/* Verdict */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">
          Why no action? — {selected}
        </div>
        <div className="p-3 text-sm leading-relaxed">{verdictText}</div>
        {avgSignals && (
          <div className="px-3 pb-3">
            <div className="text-xs muted mb-1">Average signal blend across {runs.length} run(s)</div>
            <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs font-mono">
              {avgSignals.map(({ key, avg }) => (
                <span key={key} className={probClass(avg)}>
                  {SIGNAL_LABELS[key] ?? key} {fmt(avg, 3)}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Explainer + day summary */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 mb-3">
        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">How the decision is made</div>
          <div className="p-3 text-xs space-y-2">
            <div>
              <span className="muted">final = Σ(wᵢ·pᵢ) / Σwᵢ</span> over 10 signals, then:
            </div>
            <div className="flex gap-2 flex-wrap">
              <span className="badge up">CALL ≥ {CALL_THRESHOLD.toFixed(2)}</span>
              <span className="badge down">PUT ≤ {PUT_THRESHOLD.toFixed(2)}</span>
              <span className="badge muted">else HOLD</span>
            </div>
            <div className="grid grid-cols-3 gap-x-2 gap-y-0.5 font-mono">
              {Object.keys(DEFAULT_WEIGHTS).map((k) => (
                <span key={k} className="muted">
                  {SIGNAL_LABELS[k] ?? k} <span className="text-fg-1">{(weights[k] ?? DEFAULT_WEIGHTS[k]).toFixed(2)}</span>
                </span>
              ))}
            </div>
            <div className="muted leading-relaxed pt-1">Gates that can block a CALL/PUT → HOLD:</div>
            <ul className="muted leading-relaxed list-disc pl-4 space-y-0.5">
              <li>Economic event blackout (FOMC/NFP ±hours; CPI/PBOC/Expiry −50% size)</li>
              <li>IV-percentile gate: block at IV pct ≥ 0.75, reduce at ≥ 0.60</li>
              <li>Conviction gate: confidence ≥ 0.15</li>
              <li>Consecutive-loss cooldown: 3 same-dir losses in 5d → 48h block</li>
              <li>Time windows (HKT): 09:35–11:00, 14:00–15:30</li>
              <li>Expiry safety: DTE ≥ 2, Friday 10:00 cutoff</li>
              <li>Max 3 open positions · daily loss limit 5000 HKD</li>
              <li>3-veto rule: model extreme vs 3+ opposing factors → HOLD</li>
            </ul>
          </div>
        </div>

        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">Day summary — {selected}</div>
          <div className="p-3 grid grid-cols-2 gap-3 text-xs">
            <DayStat label="Runs" value={String(runs.length)} />
            <DayStat label="Traded" value={tradedDates.has(selected) ? "yes" : "no"} valueClass={tradedDates.has(selected) ? "up" : "muted"} />
            <DayStat
              label="Directional signals"
              value={String(runs.filter((r) => r.direction === "CALL" || r.direction === "PUT").length)}
            />
            <DayStat
              label="Prob range"
              value={fmtRange(runs.map((r) => r.final_prob))}
            />
          </div>
          {runs.length > 1 && (
            <div className="px-3 pb-3">
              <div className="text-xs muted mb-1">final_prob across the day (band {PUT_THRESHOLD.toFixed(2)}–{CALL_THRESHOLD.toFixed(2)})</div>
              <ProbChart runs={runs} />
            </div>
          )}
        </div>
      </div>

      {/* Runs table */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">Runs — {selected}</div>
        <div className="overflow-auto">
          {runs.length === 0 ? (
            <div className="p-3 muted text-xs">no runs this day (weekend/holiday or pipeline offline)</div>
          ) : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Direction</th>
                  <th>Final</th>
                  <th>Conf</th>
                  <th>Agree</th>
                  <th>Outcome</th>
                  <th>Detail</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => {
                  const isActive = focusTs === r.ts;
                  const dir = r.direction ?? "—";
                  const dirClass = dir === "CALL" ? "up" : dir === "PUT" ? "down" : "muted";
                  return (
                    <tr key={r.ts} className={isActive ? "bg-line-1/30" : ""}>
                      <td className="muted text-xs font-mono">
                        <a href={dayUrl(selected, r.ts)} className="hover:text-up">{hhmm(r.ts)}</a>
                      </td>
                      <td className={dirClass}>{dir}</td>
                      <td className={`num ${probClass(r.final_prob)}`}>{fmt(r.final_prob, 4)}</td>
                      <td className="num muted">{fmt(r.confidence, 3)}</td>
                      <td className="text-xs muted">{r.agreement ?? (r.hasDecision ? "—" : "")}</td>
                      <td className="text-xs">{outcomeBadge(r.outcome)}</td>
                      <td className="text-xs muted max-w-[280px] truncate" title={r.detail ?? ""}>{r.detail ?? "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* Drill-down: signal breakdown */}
      {focusRun && (
        <div className="card mb-3">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">
            {hhmm(focusRun.ts)} — signal breakdown
          </div>
          <div className="p-3 grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div>
              {focusRun.hasDecision && focusRun.decision?.signals ? (
                <SignalBreakdown decision={focusRun.decision} weights={weights} />
              ) : (
                <div className="muted text-xs">
                  No per-signal breakdown for this run (pre-upgrade skip row).
                  <div className="mt-2">
                    reason <span className="font-mono">{focusRun.reason_code ?? "—"}</span> · prob {fmt(focusRun.final_prob, 4)} · {focusRun.detail ?? ""}
                  </div>
                </div>
              )}
            </div>
            <div>
              <ContextSnippets ts={focusRun.ts} ivRows={ivRows} sentRows={sentRows} />
            </div>
          </div>
          {focusRun.decision?.mirofish && (
            <div className="px-3 pb-3 text-xs muted font-mono">
              MiroFish: {focusRun.decision.mirofish.status} · factor {focusRun.decision.mirofish.factor ?? "—"} ·
              run {focusRun.decision.mirofish.run_id ?? "—"} · seed {focusRun.decision.mirofish.seed_sha256?.slice(0, 12) ?? "—"}…
              {focusRun.decision.mirofish.detail ? ` · ${focusRun.decision.mirofish.detail}` : ""}
            </div>
          )}
        </div>
      )}

      {/* Skip-reason rollup (14d) */}
      <div className="card">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Skip reasons — last 14 days</span>
          <span className="normal-case tracking-normal muted">why runs declined to trade</span>
        </div>
        <div className="overflow-auto">
          {rollup.size === 0 ? (
            <div className="p-3 muted text-xs">no skips recorded</div>
          ) : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Reason</th>
                  <th>Count</th>
                  <th>Avg final prob</th>
                  <th>Meaning</th>
                </tr>
              </thead>
              <tbody>
                {[...rollup.entries()]
                  .sort((a, b) => b[1].count - a[1].count)
                  .map(([rc, e]) => (
                    <tr key={rc}>
                      <td className="font-mono text-xs">{rc}</td>
                      <td className="num">{e.count}</td>
                      <td className={`num ${probClass(e.probN ? e.probSum / e.probN : null)}`}>
                        {e.probN ? fmt(e.probSum / e.probN, 4) : "—"}
                      </td>
                      <td className="text-xs muted">{REASON_MEANINGS[rc] ?? "—"}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}

const REASON_MEANINGS: Record<string, string> = {
  NO_EDGE: "final prob inside no-trade band [0.47–0.53]",
  CONVICTION_LOW: "directional signal but confidence below 0.15 gate",
  TIME_WINDOW: "outside permitted HKT entry windows",
  EVENT_BLOCK: "economic calendar blackout (FOMC/NFP/CPI…)",
  MIROFISH_BLOCK: "MiroFish paper risk gate: quantity-one entry would floor below one contract",
  EXPIRY_SAFETY: "too close to expiry / Friday cutoff",
  NO_LIQUID_OPTION: "signal fired but no liquid option in chain",
  EXPIRY_CONC: "same-direction position already in that expiry",
  MAX_POS: "max open positions reached",
  DAILY_LOSS: "daily loss limit hit",
  IDEMPOTENCY: "already submitted this cycle",
  OTHER: "other",
};

function computeVerdict(day: HSIDayDecisions | null, traded: boolean): React.ReactNode {
  if (!day) return <span className="muted">No data for this day.</span>;
  const runs = buildRuns(day);
  if (runs.length === 0) {
    return <span className="muted">No runs recorded (weekend/holiday or pipeline offline).</span>;
  }
  if (traded) {
    return (
      <span>
        <span className="up">Action taken</span> this day — see the{" "}
        <a href="/hsi-options" className="text-up">Overview</a> tab for fills. {runs.length} decision run(s) logged.
      </span>
    );
  }
  const sigRuns = runs.filter((r) => r.direction === "CALL" || r.direction === "PUT");
  if (sigRuns.length > 0) {
    const gates = new Set(sigRuns.map((r) => r.reason_code ?? "gated").filter((x) => x && x !== "HOLD"));
    const strongest = [...sigRuns].sort((a, b) => Math.abs((b.final_prob ?? 0.5) - 0.5) - Math.abs((a.final_prob ?? 0.5) - 0.5))[0];
    return (
      <span>
        <span className="warn">{sigRuns.length} directional signal(s) fired</span> but{" "}
        <span className="warn">none reached execution</span> — blocked by: {gates.size ? [...gates].join(", ") : "a downstream gate"}.
        Strongest: <span className={probClass(strongest.final_prob)}>{strongest.direction} {fmt(strongest.final_prob, 3)}</span> at {hhmm(strongest.ts)}.
      </span>
    );
  }
  // all HOLD
  const probs = runs.map((r) => Number(r.final_prob)).filter((p) => isFinite(p));
  if (probs.length === 0) {
    return <span className="muted">No probability data recorded this day.</span>;
  }
  const min = Math.min(...probs);
  const max = Math.max(...probs);
  const gapCall = CALL_THRESHOLD - max;
  const gapPut = min - PUT_THRESHOLD;
  const closest = gapCall <= gapPut
    ? <>CALL (needed ≥ {CALL_THRESHOLD}, gap {gapCall.toFixed(3)})</>
    : <>PUT (needed ≤ {PUT_THRESHOLD}, gap {gapPut.toFixed(3)})</>;
  return (
    <span>
      <span className="muted">No edge all day:</span> {runs.length} runs, final prob{" "}
      <span className="font-mono">{min.toFixed(3)}–{max.toFixed(3)}</span> stayed inside the no-trade band{" "}
      [{PUT_THRESHOLD}–{CALL_THRESHOLD}]. Closest to firing: {closest}.
    </span>
  );
}

function computeAvgSignals(day: HSIDayDecisions | null): { key: string; avg: number }[] | null {
  if (!day || day.decisions.length === 0) return null;
  const sums = new Map<string, { s: number; n: number }>();
  for (const d of day.decisions) {
    const sig = d.signals;
    if (!sig) continue;
    for (const [k, v] of Object.entries(sig)) {
      if (v == null || !isFinite(Number(v))) continue;
      const e = sums.get(k) ?? { s: 0, n: 0 };
      e.s += Number(v); e.n++;
      sums.set(k, e);
    }
  }
  if (sums.size === 0) return null;
  return [...sums.entries()]
    .map(([k, e]) => ({ key: k, avg: e.s / e.n }))
    .sort((a, b) => Math.abs(a.avg - 0.5) - Math.abs(b.avg - 0.5));
}

function fmtRange(probs: (number | null | undefined)[]): string {
  const ps = probs.map((p) => Number(p)).filter((p) => isFinite(p));
  if (ps.length === 0) return "—";
  return `${Math.min(...ps).toFixed(3)}–${Math.max(...ps).toFixed(3)}`;
}

function outcomeBadge(outcome: string): React.ReactNode {
  if (outcome === "HOLD" || outcome === "NO_EDGE") return <span className="muted">no edge</span>;
  if (outcome === "CONVICTION_LOW") return <span className="badge warn">conviction</span>;
  if (outcome === "TIME_WINDOW") return <span className="badge muted">time window</span>;
  if (outcome === "EVENT_BLOCK") return <span className="badge warn">event block</span>;
  if (outcome === "MIROFISH_BLOCK") return <span className="badge down">MiroFish block</span>;
  if (outcome === "EXPIRY_SAFETY") return <span className="badge muted">expiry</span>;
  if (outcome === "TRADE") return <span className="badge up">trade</span>;
  if (outcome === "signal") return <span className="badge warn">signal</span>;
  return <span className="badge muted">{outcome}</span>;
}

function DayStat({ label, value, valueClass = "" }: { label: string; value: string; valueClass?: string }) {
  return (
    <div>
      <div className="text-fg-2">{label}</div>
      <div className={`text-lg font-mono ${valueClass}`}>{value}</div>
    </div>
  );
}

// final_prob across the day with the no-trade band shaded. Fixed 0..1 domain.
function ProbChart({ runs }: { runs: RunRow[] }) {
  const ps = runs.map((r) => Number(r.final_prob)).filter((p) => isFinite(p));
  if (ps.length < 2) return <div className="muted text-xs">not enough points</div>;
  const W = 320, H = 60, pad = 3;
  const w = W - pad * 2, h = H - pad * 2;
  const y = (v: number) => pad + h - (v - 0) * h; // domain fixed [0,1]
  const xStep = ps.length > 1 ? w / (ps.length - 1) : w;
  const line = ps.map((v, i) => `${i === 0 ? "M" : "L"}${(pad + i * xStep).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const yCall = y(CALL_THRESHOLD), yPut = y(PUT_THRESHOLD), yMid = y(0.5);
  return (
    <svg width={W} height={H} className="block" role="img">
      <rect x={pad} y={yCall} width={w} height={yPut - yCall} fill="#2a3344" fillOpacity={0.35} />
      <line x1={pad} y1={yCall} x2={W - pad} y2={yCall} stroke="#3a4358" strokeWidth={0.5} strokeDasharray="3,2" />
      <line x1={pad} y1={yPut} x2={W - pad} y2={yPut} stroke="#3a4358" strokeWidth={0.5} strokeDasharray="3,2" />
      <line x1={pad} y1={yMid} x2={W - pad} y2={yMid} stroke="#2a3344" strokeWidth={0.5} />
      <path d={line} fill="none" stroke="#7aa2f7" strokeWidth={1.4} />
    </svg>
  );
}

function SignalBreakdown({ decision, weights }: { decision: HSIDecisionRow; weights: Record<string, number> }) {
  const sig = decision.signals ?? {};
  const rows = Object.keys(DEFAULT_WEIGHTS).map((k) => {
    const p = sig[k];
    const w = weights[k] ?? DEFAULT_WEIGHTS[k];
    const contribution = p == null || !isFinite(Number(p)) ? null : Number(p) * w;
    const pull = p == null || !isFinite(Number(p)) ? null : (Number(p) - 0.5) * w; // signed
    return { key: k, p: p == null ? null : Number(p), w, contribution, pull };
  });
  // sort by magnitude of pull (what moved the needle hardest), nulls last
  rows.sort((a, b) => {
    const ap = a.pull == null ? -1 : Math.abs(a.pull);
    const bp = b.pull == null ? -1 : Math.abs(b.pull);
    return bp - ap;
  });
  return (
    <div>
      <div className="text-xs muted mb-2">
        final <span className={`font-mono ${probClass(decision.final_prob)}`}>{fmt(decision.final_prob, 4)}</span> →{" "}
        <span className={decision.direction === "CALL" ? "up" : decision.direction === "PUT" ? "down" : "muted"}>{decision.direction}</span>
        {decision.trade_blocked && <span className="badge warn ml-2">blocked: {decision.block_reason || "event"}</span>}
      </div>
      <table className="tight">
        <thead>
          <tr><th>Signal</th><th>Weight</th><th>Prob</th><th>Contrib (w·p)</th><th>Pull</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.key}>
              <td className="text-xs">{SIGNAL_LABELS[r.key] ?? r.key}</td>
              <td className="num text-xs muted">{r.w.toFixed(2)}</td>
              <td className={`num ${probClass(r.p)}`}>{r.p == null ? "n/a" : fmt(r.p, 3)}</td>
              <td className="num text-xs">{r.contribution == null ? "—" : fmt(r.contribution, 4)}</td>
              <td className={`num text-xs ${r.pull == null ? "muted" : r.pull > 0 ? "up" : r.pull < 0 ? "down" : "muted"}`}>
                {r.pull == null ? "—" : (r.pull > 0 ? "+" : "") + r.pull.toFixed(4)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {decision.detail ? <div className="text-xs muted mt-2">detail: {decision.detail}</div> : null}
    </div>
  );
}

function ContextSnippets({ ts, ivRows, sentRows }: { ts: string; ivRows: any[]; sentRows: any[] }) {
  const t = tsMs(ts);
  const nearestIv = nearestByTs(ivRows, t, "ts");
  const nearestSent = nearestByTs(sentRows, t, "timestamp");
  const ivVal = nearestIv ? Number(nearestIv.iv ?? nearestIv.atm_iv) : null;
  return (
    <div>
      <div className="text-xs muted mb-2">Context near this run</div>
      <table className="tight">
        <tbody>
          <tr>
            <td className="muted text-xs">IV (nearest)</td>
            <td className="num">{ivVal != null && isFinite(ivVal) ? fmt(ivVal, 4) : "—"}</td>
          </tr>
          <tr>
            <td className="muted text-xs">News sentiment (nearest)</td>
            <td className={`num ${nearestSent ? probClass(Number(nearestSent.sentiment) > 0 ? 0.9 : Number(nearestSent.sentiment) < 0 ? 0.1 : 0.5) : ""}`}>
              {nearestSent ? fmt(nearestSent.sentiment, 3) : "—"}
            </td>
          </tr>
          {nearestSent?.article_count != null && (
            <tr>
              <td className="muted text-xs">Articles</td>
              <td className="num">{nearestSent.article_count}</td>
            </tr>
          )}
        </tbody>
      </table>
      {nearestSent?.top_headlines?.[0]?.title && (
        <div className="text-xs muted mt-2 leading-relaxed">“{nearestSent.top_headlines[0].title}”</div>
      )}
    </div>
  );
}

function nearestByTs(rows: any[], t: number, field: string): any | null {
  if (!rows.length) return null;
  let best: any = null;
  let bestD = Infinity;
  for (const r of rows) {
    const rt = tsMs(r[field]);
    if (!isFinite(rt)) continue;
    const d = Math.abs(rt - t);
    if (d < bestD) { bestD = d; best = r; }
  }
  // only if within 30 min
  return bestD <= 30 * 60_000 ? best : null;
}
