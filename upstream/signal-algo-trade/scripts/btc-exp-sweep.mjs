/**
 * BTCUSD experimental filter sweep — zone age, ATR cap, trend filter.
 * Apr 25 – May 15 2026.
 */
const API  = 'http://localhost:3000';
const PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-04-26-gate-pass.pine';
const SYM  = 'BTCMAY26';
const FROM = '2026-04-25T00:00:00Z';
const TO   = '2026-05-15T06:00:00Z';

async function bt(inputs = {}) {
  const res = await fetch(`${API}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol: SYM, from: FROM, to: TO, scriptPath: PINE,
                           inputs, warmupBars: 1100, maxLogs: 3 }),
  });
  if (!res.ok) { const e = await res.json(); throw new Error(e.error || res.statusText); }
  return res.json();
}

function fmt(label, d) {
  const p = d?.performance;
  if (!p || p.totalTrades === 0) return `  ${label.padEnd(44)} N=0\n`;
  const pf  = p.profitFactor?.toFixed(2) ?? '-';
  const wr  = p.winRate?.toFixed(0) ?? '-';
  const pnl = p.netProfit?.toFixed(0) ?? '-';
  const t   = p.trades || [];
  return `  ${label.padEnd(44)} N=${String(p.totalTrades).padEnd(3)} PF=${String(pf).padEnd(6)} WR=${wr}%  L:${t.filter(x=>x.direction==='long').length}/S:${t.filter(x=>x.direction==='short').length}  PnL=${pnl}\n`;
}

const CONFIGS = [
  { label: 'baseline (all filters off)',            inputs: {} },

  // Zone Age filter
  { label: 'zone_age=50',                           inputs: { 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 50 } },
  { label: 'zone_age=100',                          inputs: { 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 100 } },
  { label: 'zone_age=150',                          inputs: { 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 150 } },
  { label: 'zone_age=200',                          inputs: { 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 200 } },

  // ATR Cap
  { label: 'atr_cap=0.10%',                        inputs: { 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.10 } },
  { label: 'atr_cap=0.15%',                        inputs: { 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.15 } },
  { label: 'atr_cap=0.20%',                        inputs: { 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.20 } },
  { label: 'atr_cap=0.25%',                        inputs: { 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.25 } },
  { label: 'atr_cap=0.30%',                        inputs: { 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.30 } },

  // Trend filter
  { label: 'trend=50',                              inputs: { 'Trend Filter — align with macro trend': true, 'Trend Period (bars)': 50 } },
  { label: 'trend=100',                             inputs: { 'Trend Filter — align with macro trend': true, 'Trend Period (bars)': 100 } },
  { label: 'trend=200',                             inputs: { 'Trend Filter — align with macro trend': true, 'Trend Period (bars)': 200 } },

  // Combos
  { label: 'zone_age=100 + atr_cap=0.20%',         inputs: { 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 100, 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.20 } },
  { label: 'zone_age=100 + atr_cap=0.15%',         inputs: { 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 100, 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.15 } },

  // Also try with both directions since BTC ranging
  { label: 'both dirs + zone_age=100',              inputs: { 'Trade Shorts': true, 'Zone Age — require price visited this level before': true, 'Zone Age (bars back)': 100 } },
  { label: 'both dirs + atr_cap=0.20%',             inputs: { 'Trade Shorts': true, 'ATR Cap — skip signals in noisy markets': true, 'Max ATR (% of price)': 0.20 } },
];

console.log(`\nBTCUSD experimental filters — Apr 25 – May 15 2026`);
console.log(`${'═'.repeat(78)}`);
console.log(`  Config                                       N    PF      WR     L/S   PnL`);
console.log(`${'─'.repeat(78)}`);

for (const { label, inputs } of CONFIGS) {
  try {
    const d = await bt(inputs);
    process.stdout.write(fmt(label, d));
  } catch (e) {
    process.stdout.write(`  ${label.padEnd(44)} ERROR: ${e.message}\n`);
  }
}
console.log('\nDone.');
