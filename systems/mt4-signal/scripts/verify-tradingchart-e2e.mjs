#!/usr/bin/env node
import { execSync, spawnSync } from 'child_process';
import { existsSync, readFileSync } from 'fs';

const DEFAULT_API_BASE = process.env.SIGNAL_API_BASE || 'https://signal-api.nexvision.cc';
const DEFAULT_REQUIRED = ['XAUUSD', 'BTCUSD', 'USDINDEX', 'US50', 'WTI'];
const DEFAULT_STALE_MINUTES = 30;

const RUNNERS = {
  XAUUSD: '/home/herbert/tradingchart/scripts/backtests/run-xauusd-backtest.mjs',
  BTCUSD: '/home/herbert/tradingchart/scripts/backtests/run-btc-backtest.mjs',
  USDINDEX: '/home/herbert/tradingchart/scripts/backtests/run-dx-backtest.mjs',
  US50: '/home/herbert/tradingchart/scripts/backtests/run-usa500-backtest.mjs',
  WTI: '/home/herbert/tradingchart/scripts/backtests/run-wti-backtest.mjs',
};

const API_SYMBOL_ALIASES = {
  US50: ['US50', 'USA500', 'US500', 'SPX500', 'SPX500USD'],
};

const CSV_BY_SYMBOL = {
  XAUUSD: '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv',
  BTCUSD: '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv',
  USDINDEX: '/home/herbert/signal-algo-trade/US_Dollar_Index_GMT+0_NO-DST_M1.csv',
  US50: '/home/herbert/signal-algo-trade/USA_500_Index_GMT+0_NO-DST_M1.csv',
  WTI: '/home/herbert/signal-algo-trade/WTI_GMT+0_NO-DST_M1.csv',
};

function parseArgs(argv) {
  const opts = {
    apiBase: DEFAULT_API_BASE,
    apiKey: process.env.SIGNAL_API_ADMIN_KEY || '',
    required: [...DEFAULT_REQUIRED],
    staleMinutes: DEFAULT_STALE_MINUTES,
    skipBacktests: false,
  };

  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--api-base') {
      opts.apiBase = argv[++i] || opts.apiBase;
      continue;
    }
    if (arg === '--api-key') {
      opts.apiKey = argv[++i] || '';
      continue;
    }
    if (arg === '--required') {
      const raw = argv[++i] || '';
      opts.required = raw.split(',').map((v) => v.trim().toUpperCase()).filter(Boolean);
      continue;
    }
    if (arg === '--stale-minutes') {
      const raw = Number(argv[++i]);
      if (!Number.isFinite(raw) || raw < 0) throw new Error('--stale-minutes must be >= 0');
      opts.staleMinutes = raw;
      continue;
    }
    if (arg === '--skip-backtests') {
      opts.skipBacktests = true;
      continue;
    }
    if (arg === '--help' || arg === '-h') {
      printHelp();
      process.exit(0);
    }
    throw new Error(`Unknown argument: ${arg}`);
  }

  return opts;
}

function printHelp() {
  console.log(`Usage:
  node scripts/verify-tradingchart-e2e.mjs [options]

Options:
  --api-base <url>           Signal API base URL (default: ${DEFAULT_API_BASE})
  --api-key <key>            API key (default: SIGNAL_API_ADMIN_KEY or kubectl secret)
  --required <A,B,C>         Required collector symbols (default: ${DEFAULT_REQUIRED.join(',')})
  --stale-minutes <n>        Max allowed bar age for required symbols (default: ${DEFAULT_STALE_MINUTES})
  --skip-backtests           Skip tradingchart smoke backtests
  --help                     Show this help
`);
}

function resolveApiKey(explicitKey) {
  if (explicitKey && explicitKey.trim() !== '') return explicitKey.trim();
  try {
    const b64 = execSync("kubectl get secret signal-api-secret -n algotrade -o jsonpath='{.data.ADMIN_API_KEY}'", {
      stdio: ['ignore', 'pipe', 'ignore'],
      encoding: 'utf8',
    }).trim();
    if (!b64) return '';
    return Buffer.from(b64, 'base64').toString('utf8').trim();
  } catch {
    return '';
  }
}

async function apiGet(apiBase, apiKey, path, params = {}) {
  const url = new URL(path, apiBase);
  for (const [k, v] of Object.entries(params)) {
    url.searchParams.set(k, String(v));
  }

  const resp = await fetch(url, { headers: { 'X-API-Key': apiKey } });
  const text = await resp.text();
  let body;
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = { raw: text };
  }
  if (!resp.ok) {
    throw new Error(`${resp.status} ${resp.statusText}: ${text}`);
  }
  return body;
}

function parseLatestCsvDate(csvPath) {
  if (!existsSync(csvPath)) return null;
  const lines = readFileSync(csvPath, 'utf8').trim().split(/\r?\n/);
  if (lines.length <= 1) return null;
  const last = lines[lines.length - 1].split(',');
  if (last.length < 2) return null;
  const ts = new Date(`${last[0].replace(/\./g, '-') }T${last[1]}Z`);
  return Number.isNaN(ts.getTime()) ? null : ts;
}

function symbolCandidates(symbol) {
  const normalized = String(symbol || '').toUpperCase();
  return API_SYMBOL_ALIASES[normalized] || [normalized];
}

function dateOnly(ts) {
  return ts.toISOString().slice(0, 10);
}

function runSmokeBacktest(symbol) {
  const runner = RUNNERS[symbol];
  if (!runner || !existsSync(runner)) {
    return { ok: false, skipped: true, reason: `runner missing for ${symbol}` };
  }

  const csvPath = CSV_BY_SYMBOL[symbol];
  const latest = parseLatestCsvDate(csvPath);
  if (!latest) {
    return { ok: false, skipped: true, reason: `csv missing/empty for ${symbol}` };
  }

  const start = new Date(latest.getTime() - (24 * 60 * 60 * 1000));
  const cmd = ['node', runner, dateOnly(start), dateOnly(latest)];
  const proc = spawnSync(cmd[0], cmd.slice(1), { encoding: 'utf8' });
  if (proc.status !== 0) {
    return { ok: false, skipped: false, reason: `runner failed (${proc.status}) ${proc.stderr || proc.stdout}` };
  }
  return { ok: true, skipped: false, reason: 'ok' };
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  opts.apiKey = resolveApiKey(opts.apiKey);

  if (!opts.apiKey) {
    throw new Error('Missing API key. Provide --api-key, set SIGNAL_API_ADMIN_KEY, or allow kubectl secret lookup.');
  }

  console.log(`E2E verify start: base=${opts.apiBase} required=${opts.required.join(',')} stale<=${opts.staleMinutes}m`);

  const publisher = await apiGet(opts.apiBase, opts.apiKey, '/api/v1/instruments', { scope: 'collector' });
  const consumer = await apiGet(opts.apiBase, opts.apiKey, '/api/v1/instruments', { scope: 'live' });

  const publisherSymbols = new Set((publisher.symbols || []).map((s) => String(s).toUpperCase()));
  const consumerSymbols = new Set((consumer.symbols || []).map((s) => String(s).toUpperCase()));

  console.log(`Collector symbols: ${(publisher.symbols || []).join(',') || '(none)'}`);
  console.log(`Live symbols     : ${(consumer.symbols || []).join(',') || '(none)'}`);

  let hasError = false;

  for (const symbol of opts.required) {
    const candidates = symbolCandidates(symbol);
    const listedSymbol = candidates.find((candidate) => publisherSymbols.has(candidate));
    if (!listedSymbol) {
      hasError = true;
      console.log(`ERROR ${symbol}: missing from collector symbols`);
      continue;
    }

    let latest = null;
    let usedSymbol = listedSymbol;
    for (const candidate of candidates) {
      const history = await apiGet(opts.apiBase, opts.apiKey, '/api/v1/bars/history', {
        symbol: candidate,
        timeframe: 'M1',
        limit: 1,
      });
      const candidateLatest = history?.bars?.[history.bars.length - 1]?.open_time || null;
      if (candidateLatest) {
        latest = candidateLatest;
        usedSymbol = candidate;
        break;
      }
    }
    if (!latest) {
      hasError = true;
      console.log(`ERROR ${symbol}: no bars returned by signal-api`);
      continue;
    }

    const ageMinutes = (Date.now() - new Date(latest).getTime()) / 60000;
    if (!Number.isFinite(ageMinutes) || ageMinutes > opts.staleMinutes) {
      hasError = true;
      console.log(`ERROR ${symbol}: stale bars age=${ageMinutes.toFixed(1)}m latest=${latest}`);
    } else {
      console.log(`OK   ${symbol}: api_symbol=${usedSymbol} latest=${latest} age=${ageMinutes.toFixed(1)}m`);
    }
  }

  const sync = spawnSync('node', [
    '/home/herbert/signal-algo-trade/scripts/sync-signal-api-bars-to-csv.mjs',
    '--api-base', opts.apiBase,
    '--api-key', opts.apiKey,
    '--symbols', opts.required.join(','),
    '--strict',
  ], { encoding: 'utf8' });

  if (sync.stdout) process.stdout.write(sync.stdout);
  if (sync.stderr) process.stderr.write(sync.stderr);
  if (sync.status !== 0) {
    hasError = true;
    console.log(`ERROR sync step failed with exit=${sync.status}`);
  }

  if (!opts.skipBacktests) {
    for (const symbol of opts.required) {
      const result = runSmokeBacktest(symbol);
      if (result.skipped) {
        console.log(`WARN ${symbol}: backtest skipped (${result.reason})`);
        continue;
      }
      if (!result.ok) {
        hasError = true;
        console.log(`ERROR ${symbol}: backtest failed (${result.reason})`);
      } else {
        console.log(`OK   ${symbol}: backtest smoke passed`);
      }
    }
  }

  if (hasError) {
    process.exit(1);
  }

  console.log('E2E verify passed');
}

main().catch((error) => {
  console.error(`FATAL: ${error.message}`);
  process.exit(1);
});
