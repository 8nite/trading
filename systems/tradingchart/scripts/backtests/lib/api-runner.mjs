/**
 * Shared backtest API client for all runner scripts.
 * All backtests go through the tradingchart server at http://localhost:3000/api/backtest.
 */

const API_BASE = process.env.TRADINGCHART_URL || 'http://localhost:3000';

// ── Arg parsing ─────────────────────────────────────────────────────────────

function parseInputValue(raw) {
  if (raw === 'true')  return true;
  if (raw === 'false') return false;
  if (raw === '')      return '';
  const n = Number(raw);
  return Number.isNaN(n) ? raw : n;
}

function applyPairs(raw, inputs) {
  for (const chunk of raw.split(';')) {
    const pair = chunk.trim();
    if (!pair) continue;
    if (!pair.includes('=')) throw new Error(`Expected "Name=Value", got "${pair}"`);
    const eq = pair.indexOf('=');
    inputs[pair.slice(0, eq).trim()] = parseInputValue(pair.slice(eq + 1).trim());
  }
}

export function parseArgs(argv, defaultScriptPath) {
  const inputs = {};
  const rest   = [];
  let scriptPath = defaultScriptPath;
  let timeframe = '1m';

  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--script') { scriptPath = argv[++i]; continue; }
    if (argv[i] === '--input')  { applyPairs(argv[++i], inputs); continue; }
    if (argv[i] === '--timeframe') { timeframe = argv[++i]; continue; }
    rest.push(argv[i]);
  }
  return { inputs, rest, scriptPath, timeframe };
}

// ── API call ─────────────────────────────────────────────────────────────────

export async function runBacktest({ symbol, from, to, scriptPath, inputs = {}, warmupBars = 2000, maxLogs = 100, timeframe = '1m' }) {
  let res;
  try {
    res = await fetch(`${API_BASE}/api/backtest`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol, from, to, scriptPath, inputs, warmupBars, maxLogs, timeframe }),
    });
  } catch (err) {
    throw new Error(`Cannot reach tradingchart server at ${API_BASE}: ${err.message}\nIs "systemctl --user start tradingchart" running?`);
  }

  const data = await res.json();
  if (!res.ok) throw new Error(`Backtest API error: ${data.error || res.statusText}`);
  return data;
}

// ── Formatting ────────────────────────────────────────────────────────────────

function fmt(n, d = 2) { return n == null ? '-' : Number(n).toFixed(d); }

export function printResults(label, data) {
  const p = data.performance;
  if (!p || p.totalTrades === 0) {
    console.log(`\n[${label}]  ⚠  No trades  (${data.bars} bars, ${data.executionTime})`);
    if (data.logs?.length) {
      console.log('  Last logs:');
      data.logs.slice(-5).forEach(l => console.log('   ', l));
    }
    return;
  }

  const trades  = p.trades || [];
  const longs   = trades.filter(t => t.direction === 'long');
  const shorts  = trades.filter(t => t.direction === 'short');
  const lWR     = longs.length  ? longs.filter(t => t.pnl > 0).length  / longs.length  * 100 : 0;
  const sWR     = shorts.length ? shorts.filter(t => t.pnl > 0).length / shorts.length * 100 : 0;
  const pf      = (wins, losses) => losses > 0 ? wins / losses : wins > 0 ? Infinity : 0;
  const lPF     = pf(longs.filter(t=>t.pnl>0).reduce((s,t)=>s+t.pnl,0), Math.abs(longs.filter(t=>t.pnl<=0).reduce((s,t)=>s+t.pnl,0)));
  const sPF     = pf(shorts.filter(t=>t.pnl>0).reduce((s,t)=>s+t.pnl,0), Math.abs(shorts.filter(t=>t.pnl<=0).reduce((s,t)=>s+t.pnl,0)));

  const range = `${data.dataRange.from.slice(0,10)} → ${data.dataRange.to.slice(0,10)}`;

  console.log(`\n${'═'.repeat(66)}`);
  console.log(` ${label}`);
  console.log(` ${data.symbol}  •  ${data.bars} bars  •  ${range}  •  ${data.executionTime}`);
  console.log('═'.repeat(66));
  console.log(` Net P&L         : ${fmt(p.netProfit)}  (${fmt(p.netProfitPercent)}%)`);
  console.log(` Profit Factor   : ${fmt(p.profitFactor, 3)}`);
  console.log(` Total trades    : ${p.totalTrades}  (L:${longs.length}  S:${shorts.length})`);
  console.log(` Win rate        : ${fmt(p.winRate, 1)}%  (L:${fmt(lWR,1)}%  S:${fmt(sWR,1)}%)`);
  console.log(` Avg win         : ${fmt(p.avgWin)}     Avg loss: ${fmt(p.avgLoss)}`);
  console.log(` Max drawdown    : ${fmt(p.maxDrawdown)}  (${fmt(p.maxDrawdownPercent)}%)`);
  console.log(`${'─'.repeat(66)}`);
  console.log(` LONG  net P&L   : ${fmt(longs.reduce((s,t)=>s+t.pnl,0))}  |  PF: ${fmt(lPF,3)}  |  trades: ${longs.length}`);
  console.log(` SHORT net P&L   : ${fmt(shorts.reduce((s,t)=>s+t.pnl,0))}  |  PF: ${fmt(sPF,3)}  |  trades: ${shorts.length}`);
  console.log(`${'─'.repeat(66)}`);
}

// ── Preset windows ────────────────────────────────────────────────────────────

export const PRESETS = {
  '1wk-shock': ['2025-04-07', '2025-04-13'],
  '1wk-trend': ['2025-05-19', '2025-05-25'],
  '1wk-range': ['2025-06-23', '2025-06-29'],
  '2wk':       ['2025-04-01', '2025-04-14'],
  '1mo':       ['2025-04-01', '2025-04-30'],
  '3mo':       ['2025-04-01', '2025-06-30'],
  '6mo':       ['2025-04-01', '2025-09-30'],
  '1yr':       ['2025-03-03', '2026-03-20'],
};

export async function runPresetOrRange({ symbol, args, scriptPath, inputs, timeframe = '1m' }) {
  if (args.length === 0) {
    // default staged run
    for (const preset of ['1wk-shock', '1wk-trend', '1wk-range', '2wk', '1mo', '3mo']) {
      const [from, to] = PRESETS[preset];
      const data = await runBacktest({ symbol, from, to, scriptPath, inputs, timeframe });
      printResults(preset, data);
    }
    console.log('\n(Skipping 6mo/1yr — run explicitly if needed)');
    return;
  }

  if (PRESETS[args[0]]) {
    const [from, to] = PRESETS[args[0]];
    const data = await runBacktest({ symbol, from, to, scriptPath, inputs, timeframe });
    printResults(args[0], data);
    return;
  }

  if (args.length >= 2) {
    const [from, to] = args;
    const data = await runBacktest({ symbol, from, to, scriptPath, inputs, timeframe });
    printResults(`${from}→${to}`, data);
    return;
  }

  throw new Error(`Unknown preset "${args[0]}". Available: ${Object.keys(PRESETS).join(', ')}, or pass two dates YYYY-MM-DD YYYY-MM-DD`);
}
