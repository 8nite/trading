/**
 * BTCUSD May 2026 config sweep.
 * BTC longs-only, all 3 trades lost. Test direction/retest variations.
 */
const API  = 'http://localhost:3000';
const PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-04-26-gate-pass.pine';
const SYM  = 'BTCMAY26';
const FROM = '2026-05-01T00:00:00Z';
const TO   = '2026-05-15T06:00:00Z';

async function bt(inputs = {}) {
  const res = await fetch(`${API}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol: SYM, from: FROM, to: TO, scriptPath: PINE,
                           inputs, warmupBars: 600, maxLogs: 5 }),
  });
  if (!res.ok) { const e = await res.json(); throw new Error(e.error || res.statusText); }
  return res.json();
}

function fmt(label, d) {
  const p = d?.performance;
  const trades = p?.trades || [];
  const longs  = trades.filter(t => t.direction === 'long');
  const shorts = trades.filter(t => t.direction === 'short');
  if (!p || p.totalTrades === 0) {
    const logs = d?.logs || [];
    const skips = logs.filter(l => l.includes('SKIP') || l.includes('distance'));
    return `  ${label.padEnd(36)} N=0\n` +
           (skips.length ? `    sample: ${skips[0].slice(0,120)}\n` : '');
  }
  const pf  = p.profitFactor?.toFixed(2) ?? '-';
  const wr  = p.winRate?.toFixed(0) ?? '-';
  const pnl = p.netProfit?.toFixed(0) ?? '-';
  return `  ${label.padEnd(36)} N=${String(p.totalTrades).padEnd(3)} PF=${String(pf).padEnd(6)} WR=${wr}%  L:${longs.length}/S:${shorts.length}  PnL=${pnl}\n`;
}

const CONFIGS = [
  { label: 'deployed (longs, retest=off)',       inputs: {} },
  { label: 'shorts too (both dirs)',              inputs: { 'Trade Shorts': true } },
  { label: 'shorts only',                        inputs: { 'Trade Longs': false, 'Trade Shorts': true } },
  { label: 'retest=on',                          inputs: { 'Wait for Retest Entry': true } },
  { label: 'both dirs + mb=0.08%',               inputs: { 'Trade Shorts': true, 'Min Breakout Distance (%)': 0.08 } },
  { label: 'shorts only + mb=0.08%',             inputs: { 'Trade Longs': false, 'Trade Shorts': true, 'Min Breakout Distance (%)': 0.08 } },
  { label: 'shorts only + mb=0.12%',             inputs: { 'Trade Longs': false, 'Trade Shorts': true, 'Min Breakout Distance (%)': 0.12 } },
];

console.log(`\nBTCUSD May 2026 sweep (longs-only deployed → variations)`);
console.log(`${'═'.repeat(70)}`);
console.log(`  Config                               N    PF      WR     L/S   PnL`);
console.log(`${'─'.repeat(70)}`);

for (const { label, inputs } of CONFIGS) {
  try {
    const d = await bt(inputs);
    process.stdout.write(fmt(label, d));
  } catch (e) {
    process.stdout.write(`  ${label.padEnd(36)} ERROR: ${e.message}\n`);
  }
}
console.log('\nDone.');
