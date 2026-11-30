/**
 * SPX500 direction-split parameter sweep.
 * Tests longs vs shorts with varying min_break and min_tp.
 */

const API = 'http://localhost:3000';
const PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/SPX500_v2026-04-16-context-stable.pine';

async function bt(symbol, from, to, inputs) {
  const res = await fetch(`${API}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol, from, to, scriptPath: PINE, inputs, warmupBars: 2000, maxLogs: 0 }),
  });
  if (!res.ok) { const e = await res.json(); throw new Error(e.error || res.statusText); }
  return res.json();
}

function fmt(data) {
  const p = data?.performance;
  if (!p || p.totalTrades === 0) return { n: 0, pf: '-', wr: '-', pnl: '-' };
  return {
    n:   p.totalTrades,
    pf:  p.profitFactor?.toFixed(2) ?? '-',
    wr:  p.winRate?.toFixed(1) + '%' ?? '-',
    pnl: p.netProfit?.toFixed(0) ?? '-',
  };
}

function row(label, f) {
  const n   = String(f.n).padEnd(4);
  const pf  = String(f.pf).padEnd(6);
  const wr  = String(f.wr).padEnd(7);
  const pnl = String(f.pnl).padEnd(8);
  console.log(`  ${label.padEnd(48)} N=${n} PF=${pf} WR=${wr} PnL=${pnl}`);
}

async function sweep(title, symbol, from, to) {
  console.log(`\n${'═'.repeat(70)}`);
  console.log(` ${title}  [${symbol} ${from.slice(0,10)} → ${to.slice(0,10)}]`);
  console.log('═'.repeat(70));

  const minBreaks = [0.06, 0.08, 0.10, 0.12];
  const minTPs    = [0.30, 0.45, 0.60];

  // Baseline: current config
  const base = fmt(await bt(symbol, from, to, {}));
  row('BASELINE (both L+S, mb=0.12%, tp=0.60%, retest)', base);

  console.log();

  // Direction-only splits at default params
  const lOnly = fmt(await bt(symbol, from, to, { 'Trade Shorts': false }));
  const sOnly = fmt(await bt(symbol, from, to, { 'Trade Longs': false }));
  row('Longs only  (mb=0.12%, tp=0.60%, retest=true)', lOnly);
  row('Shorts only (mb=0.12%, tp=0.60%, retest=true)', sOnly);

  console.log();
  console.log('  ── Longs-only parameter sweep ──');
  for (const mb of minBreaks) {
    for (const tp of minTPs) {
      const r = fmt(await bt(symbol, from, to, {
        'Trade Shorts': false,
        'Min Breakout Distance (%)': mb,
        'Min TP Distance (%)': tp,
      }));
      row(`  L | mb=${mb.toFixed(2)}% tp=${tp.toFixed(2)}% retest=on `, r);
    }
  }

  // Longs with retest off
  console.log('  ── Longs no-retest sweep ──');
  for (const mb of minBreaks) {
    for (const tp of [0.30, 0.60]) {
      const r = fmt(await bt(symbol, from, to, {
        'Trade Shorts': false,
        'Wait for Retest Entry': false,
        'Min Breakout Distance (%)': mb,
        'Min TP Distance (%)': tp,
      }));
      row(`  L | mb=${mb.toFixed(2)}% tp=${tp.toFixed(2)}% retest=off`, r);
    }
  }

  console.log();
  console.log('  ── Shorts-only parameter sweep ──');
  for (const mb of minBreaks) {
    for (const tp of minTPs) {
      const r = fmt(await bt(symbol, from, to, {
        'Trade Longs': false,
        'Min Breakout Distance (%)': mb,
        'Min TP Distance (%)': tp,
      }));
      row(`  S | mb=${mb.toFixed(2)}% tp=${tp.toFixed(2)}% retest=on `, r);
    }
  }

  // Shorts with retest off
  console.log('  ── Shorts no-retest sweep ──');
  for (const mb of minBreaks) {
    for (const tp of [0.30, 0.60]) {
      const r = fmt(await bt(symbol, from, to, {
        'Trade Longs': false,
        'Wait for Retest Entry': false,
        'Min Breakout Distance (%)': mb,
        'Min TP Distance (%)': tp,
      }));
      row(`  S | mb=${mb.toFixed(2)}% tp=${tp.toFixed(2)}% retest=off`, r);
    }
  }
}

// ─── Run sweeps ──────────────────────────────────────────────────────────────

// 1. Shock week: Apr 7-13 2025 (high volatility — tariff shock)
await sweep(
  '2025 SHOCK WEEK (Apr 7–13)',
  'SPXWK',
  '2025-04-07T09:35:00Z',
  '2025-04-13T20:00:00Z',
);

// 2. Post-shock May 2025 (recovery rally — bull trend)
await sweep(
  '2025 POST-SHOCK MAY (Apr 21–May 30)',
  'SPXMAY25',
  '2025-04-21T09:35:00Z',
  '2025-05-30T20:00:00Z',
);

// 3. Recent 2026 (current bull market grind)
await sweep(
  '2026 RECENT (Apr 15–May 8)',
  'SPX500R',
  '2026-04-15T09:35:00Z',
  '2026-05-08T20:00:00Z',
);

console.log('\nDone.');
