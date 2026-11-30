/**
 * XAUUSD false-breakout regime sweep.
 * Tests: FB exit, min zone strength, consolidation bars, confirmation bars.
 * Window: full Apr 25 – May 15 2026 for more sample.
 */
const API  = 'http://localhost:3000';
const PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-03-25-best.pine';
const SYM  = 'XAUMAY26';
const FROM = '2026-04-25T00:00:00Z';
const TO   = '2026-05-15T06:00:00Z';

async function bt(inputs = {}) {
  const res = await fetch(`${API}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol: SYM, from: FROM, to: TO, scriptPath: PINE,
                           inputs, warmupBars: 600, maxLogs: 3 }),
  });
  if (!res.ok) { const e = await res.json(); throw new Error(e.error || res.statusText); }
  return res.json();
}

function fmt(label, d) {
  const p = d?.performance;
  const trades = p?.trades || [];
  const longs  = trades.filter(t => t.direction === 'long');
  const shorts = trades.filter(t => t.direction === 'short');
  if (!p || p.totalTrades === 0) return `  ${label.padEnd(42)} N=0\n`;
  const pf  = p.profitFactor?.toFixed(2) ?? '-';
  const wr  = p.winRate?.toFixed(0) ?? '-';
  const pnl = p.netProfit?.toFixed(0) ?? '-';
  return `  ${label.padEnd(42)} N=${String(p.totalTrades).padEnd(3)} PF=${String(pf).padEnd(6)} WR=${wr}%  L:${longs.length}/S:${shorts.length}  PnL=${pnl}\n`;
}

const CONFIGS = [
  // Baseline
  { label: 'baseline (deployed)',                  inputs: {} },

  // False Breakout Exit
  { label: 'FB exit on (bars=1)',                  inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 1 } },
  { label: 'FB exit on (bars=2)',                  inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 2 } },
  { label: 'FB exit on (bars=3)',                  inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 3 } },
  { label: 'FB exit on (bars=5)',                  inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 5 } },

  // Min Zone Strength
  { label: 'MZ=30 (strong zones only)',            inputs: { 'Min Zone Strength to Signal': 30 } },
  { label: 'MZ=50 (major zones only)',             inputs: { 'Min Zone Strength to Signal': 50 } },
  { label: 'MZ=100',                               inputs: { 'Min Zone Strength to Signal': 100 } },

  // Min Consolidation Before Break
  { label: 'consol=5',                             inputs: { 'Min Consolidation Bars Before Breakout': 5 } },
  { label: 'consol=10',                            inputs: { 'Min Consolidation Bars Before Breakout': 10 } },

  // Confirmation Bars
  { label: 'confirm=5',                            inputs: { 'Confirmation Bars': 5 } },

  // Combos
  { label: 'FB exit + MZ=30',                      inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 2, 'Min Zone Strength to Signal': 30 } },
  { label: 'FB exit + MZ=50',                      inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 2, 'Min Zone Strength to Signal': 50 } },
  { label: 'FB exit + consol=5',                   inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 2, 'Min Consolidation Bars Before Breakout': 5 } },
  { label: 'FB exit + MZ=30 + consol=5',           inputs: { 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 2, 'Min Zone Strength to Signal': 30, 'Min Consolidation Bars Before Breakout': 5 } },

  // Lookback variants
  { label: 'LB=500 (longer memory)',               inputs: { 'Lookback Bars (N)': 500 } },
  { label: 'LB=500 + FB exit + MZ=30',             inputs: { 'Lookback Bars (N)': 500, 'Enable False Breakout Exit': true, 'False Breakout Exit (bars)': 2, 'Min Zone Strength to Signal': 30 } },
];

console.log(`\nXAUUSD Apr 25 – May 15 2026 — false-breakout regime sweep`);
console.log(`${'═'.repeat(75)}`);
console.log(`  Config                                     N    PF      WR     L/S   PnL`);
console.log(`${'─'.repeat(75)}`);

for (const { label, inputs } of CONFIGS) {
  try {
    const d = await bt(inputs);
    process.stdout.write(fmt(label, d));
  } catch (e) {
    process.stdout.write(`  ${label.padEnd(42)} ERROR: ${e.message}\n`);
  }
}
console.log('\nDone.');
