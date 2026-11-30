/**
 * May 2026 backtest — all 5 live symbols, same 2-week window.
 * Uses each symbol's actual deployed strategy file.
 */
const API  = 'http://localhost:3000';
const BASE = '/home/herbert/signal-algo-trade/signal-api/strategy';
const FROM = '2026-05-01T00:00:00Z';
const TO   = '2026-05-15T06:00:00Z';

const SYMBOLS = [
  { sym: 'XAUMAY26',  pine: `${BASE}/XAUUSD_v2026-03-25-best.pine`,           label: 'XAUUSD' },
  { sym: 'BTCMAY26',  pine: `${BASE}/BTCUSD_v2026-04-26-gate-pass.pine`,      label: 'BTCUSD' },
  { sym: 'DXMAY26',   pine: `${BASE}/USDINDEX_v2026-04-26-gate-pass.pine`,    label: 'USDINDEX' },
  { sym: 'WTIMAY26',  pine: `${BASE}/WTI_v2026-04-26-gate-pass.pine`,         label: 'WTI' },
];

async function bt(sym, pine, inputs = {}) {
  const res = await fetch(`${API}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol: sym, from: FROM, to: TO, scriptPath: pine,
                           inputs, warmupBars: 600, maxLogs: 3 }),
  });
  if (!res.ok) { const e = await res.json(); throw new Error(e.error || res.statusText); }
  return res.json();
}

function fmt(d, label) {
  const p = d?.performance;
  const trades = p?.trades || [];
  const longs  = trades.filter(t => t.direction === 'long');
  const shorts = trades.filter(t => t.direction === 'short');
  if (!p || p.totalTrades === 0) {
    // Show skip logs to explain silence
    const logs = d?.logs || [];
    const skips = logs.filter(l => l.includes('SKIP') || l.includes('distance too small'));
    return `  ${label.padEnd(10)} N=0   (no trades)\n` +
           (skips.length ? `             sample log: ${skips[0].slice(0,120)}\n` : '');
  }
  const pf  = p.profitFactor?.toFixed(2) ?? '-';
  const wr  = p.winRate?.toFixed(0) ?? '-';
  const pnl = p.netProfit?.toFixed(0) ?? '-';
  return `  ${label.padEnd(10)} N=${String(p.totalTrades).padEnd(3)} PF=${String(pf).padEnd(6)} WR=${wr}%  L:${longs.length}/S:${shorts.length}  PnL=${pnl}\n`;
}

console.log(`\nMay 2026 (May 1–15) — live strategy configs`);
console.log(`${'═'.repeat(65)}`);
console.log(`  Symbol     Trades  PF      WR     L/S   PnL`);
console.log(`${'─'.repeat(65)}`);

for (const { sym, pine, label } of SYMBOLS) {
  try {
    const d = await bt(sym, pine);
    process.stdout.write(fmt(d, label));
  } catch (e) {
    process.stdout.write(`  ${label.padEnd(10)} ERROR: ${e.message}\n`);
  }
}

// Also run XAUUSD with loosened params to check if it CAN trade
console.log(`\n${'─'.repeat(65)}`);
console.log(`  Relaxed params (mb=0.06%, retest=off) — can these symbols trade?`);
console.log(`${'─'.repeat(65)}`);

const relaxed = { 'Min Breakout Distance (%)': 0.06, 'Wait for Retest Entry': false, 'Min TP Distance (%)': 0.20 };
for (const { sym, pine, label } of SYMBOLS) {
  try {
    const d = await bt(sym, pine, relaxed);
    process.stdout.write(fmt(d, label + '*'));
  } catch (e) {
    process.stdout.write(`  ${label.padEnd(10)} ERROR: ${e.message}\n`);
  }
}
console.log('\nDone.');
