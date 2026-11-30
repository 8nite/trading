/**
 * Validate zone_age=100 filter against the known-good historical windows.
 * If zone_age=100 doesn't kill good trades here, it's safe to deploy.
 */
const API = 'http://localhost:3000';

async function bt(sym, pine, from, to, inputs = {}) {
  const res = await fetch(`${API}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol: sym, from, to, scriptPath: pine,
                           inputs, warmupBars: 1100, maxLogs: 2 }),
  });
  if (!res.ok) { const e = await res.json(); throw new Error(e.error || res.statusText); }
  return res.json();
}

function fmt(label, d, baseline) {
  const p = d?.performance;
  if (!p || p.totalTrades === 0) {
    return `  ${label.padEnd(30)} N=0    ← KILLED (baseline N=${baseline.N} PF=${baseline.PF})\n`;
  }
  const pf  = p.profitFactor?.toFixed(2) ?? '-';
  const wr  = p.winRate?.toFixed(0) ?? '-';
  const pnl = p.netProfit?.toFixed(2) ?? '-';
  const delta_n  = p.totalTrades - baseline.N;
  const verdict  = p.totalTrades >= baseline.N * 0.7 && p.profitFactor >= baseline.PF * 0.85
    ? '✓ OK' : p.totalTrades === 0 ? '✗ KILLED' : '⚠ DEGRADED';
  return `  ${label.padEnd(30)} N=${String(p.totalTrades).padEnd(3)} PF=${String(pf).padEnd(6)} WR=${wr}%  PnL=${pnl}  ${verdict} (ΔN=${delta_n>=0?'+':''}${delta_n})\n`;
}

const XAU_PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-03-25-best.pine';
const BTC_PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-04-26-gate-pass.pine';

const ZONE_AGE_ON = { 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 100 };

console.log('\nzone_age=100 validation against known-good historical windows');
console.log('═'.repeat(75));

// ── XAUUSD ───────────────────────────────────────────────────────────────────
console.log('\nXAUUSD — Shock Week Apr 7–13 2025  (baseline: N=7, PF=6.01)');
console.log('─'.repeat(75));

const xau_shock_base = await bt('XAUUSD', XAU_PINE, '2025-04-07T00:00:00Z', '2025-04-13T23:59:00Z');
process.stdout.write(fmt('baseline (zone_age off)', xau_shock_base, { N: 7, PF: 6.01 }));

const xau_shock_age = await bt('XAUUSD', XAU_PINE, '2025-04-07T00:00:00Z', '2025-04-13T23:59:00Z', ZONE_AGE_ON);
process.stdout.write(fmt('zone_age=100', xau_shock_age, { N: 7, PF: 6.01 }));

console.log('\nXAUUSD — Full 1yr Mar 2025 – Mar 2026  (baseline: N=12, PF=2.21)');
console.log('─'.repeat(75));

const xau_1yr_base = await bt('XAUUSD', XAU_PINE, '2025-03-03T00:00:00Z', '2026-03-20T23:59:00Z');
process.stdout.write(fmt('baseline (zone_age off)', xau_1yr_base, { N: 12, PF: 2.21 }));

const xau_1yr_age = await bt('XAUUSD', XAU_PINE, '2025-03-03T00:00:00Z', '2026-03-20T23:59:00Z', ZONE_AGE_ON);
process.stdout.write(fmt('zone_age=100', xau_1yr_age, { N: 12, PF: 2.21 }));

// ── BTCUSD ───────────────────────────────────────────────────────────────────
console.log('\nBTCUSD — Nov 1–15 2025  (baseline: N=7, PF=1.90)');
console.log('─'.repeat(75));

const btc_nov_base = await bt('BTCUSD', BTC_PINE, '2025-11-01T00:00:00Z', '2025-11-15T23:59:00Z');
process.stdout.write(fmt('baseline (zone_age off)', btc_nov_base, { N: 7, PF: 1.90 }));

const btc_nov_age = await bt('BTCUSD', BTC_PINE, '2025-11-01T00:00:00Z', '2025-11-15T23:59:00Z', ZONE_AGE_ON);
process.stdout.write(fmt('zone_age=100', btc_nov_age, { N: 7, PF: 1.90 }));

console.log('\nBTCUSD — Full Nov 2025  (baseline: N=17, PF=1.21)');
console.log('─'.repeat(75));

const btc_fullnov_base = await bt('BTCUSD', BTC_PINE, '2025-11-01T00:00:00Z', '2025-11-30T23:59:00Z');
process.stdout.write(fmt('baseline (zone_age off)', btc_fullnov_base, { N: 17, PF: 1.21 }));

const btc_fullnov_age = await bt('BTCUSD', BTC_PINE, '2025-11-01T00:00:00Z', '2025-11-30T23:59:00Z', ZONE_AGE_ON);
process.stdout.write(fmt('zone_age=100', btc_fullnov_age, { N: 17, PF: 1.21 }));

console.log('\nDone.');
