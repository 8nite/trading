/**
 * SPX500 targeted direction-split sweep — focused on highest-signal combos only.
 * Tests 3 market regimes × 6 key configs = 18 total calls.
 */

const API = 'http://localhost:3000';
const PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/SPX500_v2026-04-16-context-stable.pine';

async function bt(symbol, from, to, inputs) {
  const res = await fetch(`${API}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol, from, to, scriptPath: PINE, inputs, warmupBars: 300, maxLogs: 0 }),
  });
  if (!res.ok) { const e = await res.json(); throw new Error(e.error || res.statusText); }
  return res.json();
}

function fmt(data) {
  const p = data?.performance;
  if (!p || p.totalTrades === 0) return `N=0`;
  const trades = p.trades || [];
  const longs  = trades.filter(t => t.direction === 'long');
  const shorts = trades.filter(t => t.direction === 'short');
  return `N=${p.totalTrades} PF=${p.profitFactor?.toFixed(2)} WR=${p.winRate?.toFixed(0)}% (L:${longs.length}/S:${shorts.length}) PnL=${p.netProfit?.toFixed(0)}`;
}

const CONFIGS = [
  { label: 'both   mb=0.12% tp=0.60% retest=on ', inp: {} },
  { label: 'LONGS  mb=0.12% tp=0.60% retest=on ', inp: { 'Trade Shorts': false } },
  { label: 'SHORTS mb=0.12% tp=0.60% retest=on ', inp: { 'Trade Longs': false } },
  { label: 'LONGS  mb=0.06% tp=0.30% retest=off', inp: { 'Trade Shorts': false, 'Wait for Retest Entry': false, 'Min Breakout Distance (%)': 0.06, 'Min TP Distance (%)': 0.30 } },
  { label: 'SHORTS mb=0.06% tp=0.30% retest=off', inp: { 'Trade Longs': false,  'Wait for Retest Entry': false, 'Min Breakout Distance (%)': 0.06, 'Min TP Distance (%)': 0.30 } },
  { label: 'LONGS  mb=0.08% tp=0.45% retest=off', inp: { 'Trade Shorts': false, 'Wait for Retest Entry': false, 'Min Breakout Distance (%)': 0.08, 'Min TP Distance (%)': 0.45 } },
  { label: 'SHORTS mb=0.08% tp=0.45% retest=off', inp: { 'Trade Longs': false,  'Wait for Retest Entry': false, 'Min Breakout Distance (%)': 0.08, 'Min TP Distance (%)': 0.45 } },
];

const WINDOWS = [
  { title: '2025 SHOCK WEEK  (Apr 7–13)',        sym: 'SPXWK',      from: '2025-04-07T09:35:00Z', to: '2025-04-13T20:00:00Z' },
  { title: '2025 POST-SHOCK  (Apr 28–May 2)',    sym: 'SPXPOST',    from: '2025-04-28T09:35:00Z', to: '2025-05-02T20:00:00Z' },
  { title: '2026 BULL GRIND  (May 1–8)',         sym: 'SPX2026BUL', from: '2026-05-01T09:35:00Z', to: '2026-05-08T20:00:00Z' },
];

for (const w of WINDOWS) {
  console.log(`\n${'═'.repeat(70)}`);
  console.log(` ${w.title}`);
  console.log('═'.repeat(70));
  for (const c of CONFIGS) {
    const result = await bt(w.sym, w.from, w.to, c.inp);
    console.log(`  ${c.label}  →  ${fmt(result)}`);
  }
}

console.log('\nDone.');
