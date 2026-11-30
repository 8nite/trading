#!/usr/bin/env node
import { readFileSync, writeFileSync, existsSync, statSync, renameSync, copyFileSync } from 'fs';
import { execSync } from 'child_process';

const HEADER = 'Date,Time,Open,High,Low,Close,Tick volume';
const DEFAULT_API_BASE = process.env.SIGNAL_API_BASE || 'https://signal-api.nexvision.cc';
const DEFAULT_LIMIT = 200000;
const DEFAULT_SYMBOLS = ['XAUUSD', 'BTCUSD', 'USDINDEX', 'US50', 'WTI'];

const CSV_BY_SYMBOL = {
  XAUUSD: '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv',
  BTCUSD: '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv',
  USDINDEX: '/home/herbert/signal-algo-trade/US_Dollar_Index_GMT+0_NO-DST_M1.csv',
  US50: '/home/herbert/signal-algo-trade/USA_500_Index_GMT+0_NO-DST_M1.csv',
  USA500: '/home/herbert/signal-algo-trade/USA_500_Index_GMT+0_NO-DST_M1.csv',
  WTI: '/home/herbert/signal-algo-trade/WTI_GMT+0_NO-DST_M1.csv',
};

const API_SYMBOL_ALIASES = {
  US50: ['US50', 'USA500', 'US500', 'SPX500', 'SPX500USD'],
};

function parseArgs(argv) {
  const opts = {
    apiBase: DEFAULT_API_BASE,
    apiKey: process.env.SIGNAL_API_ADMIN_KEY || '',
    symbols: [...DEFAULT_SYMBOLS],
    limit: DEFAULT_LIMIT,
    strict: false,
    force: false,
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
    if (arg === '--symbols') {
      const raw = argv[++i] || '';
      opts.symbols = raw.split(',').map((v) => v.trim().toUpperCase()).filter(Boolean);
      continue;
    }
    if (arg === '--limit') {
      const raw = Number(argv[++i]);
      if (!Number.isFinite(raw) || raw <= 0) {
        throw new Error('--limit must be a positive integer');
      }
      opts.limit = Math.floor(raw);
      continue;
    }
    if (arg === '--strict') {
      opts.strict = true;
      continue;
    }
    if (arg === '--force') {
      opts.force = true;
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
  node scripts/sync-signal-api-bars-to-csv.mjs [options]

Options:
  --api-base <url>            Signal API base URL (default: ${DEFAULT_API_BASE})
  --api-key <key>             API key (default: SIGNAL_API_ADMIN_KEY or kubectl secret)
  --symbols <A,B,C>           Symbols to sync (default: ${DEFAULT_SYMBOLS.join(',')})
  --limit <n>                 Bars per symbol request (default: ${DEFAULT_LIMIT})
  --strict                    Exit non-zero if any symbol has no API bars
  --force                     Override corruption guard and write even if existing CSV parsed 0 rows
  --help                      Show this help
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

function csvPathForSymbol(symbol) {
  return CSV_BY_SYMBOL[symbol] || `/home/herbert/signal-algo-trade/${symbol}_GMT+0_NO-DST_M1.csv`;
}

function toCsvNumber(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '0';
  return `${n}`;
}

function toCsvRow(bar) {
  const ts = new Date(bar.open_time);
  if (Number.isNaN(ts.getTime())) return null;

  const yyyy = String(ts.getUTCFullYear());
  const mm = String(ts.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(ts.getUTCDate()).padStart(2, '0');
  const hh = String(ts.getUTCHours()).padStart(2, '0');
  const mi = String(ts.getUTCMinutes()).padStart(2, '0');
  const ss = String(ts.getUTCSeconds()).padStart(2, '0');

  const date = `${yyyy}.${mm}.${dd}`;
  const time = `${hh}:${mi}:${ss}`;
  const row = `${date},${time},${toCsvNumber(bar.open)},${toCsvNumber(bar.high)},${toCsvNumber(bar.low)},${toCsvNumber(bar.close)},${Math.trunc(Number(bar.volume) || 0)}`;
  const key = `${date} ${time}`;
  return { key, row };
}

function readExistingRows(csvPath) {
  const map = new Map();
  if (!existsSync(csvPath)) return map;

  const text = readFileSync(csvPath, 'utf8');
  const lines = text.split(/\r?\n/);
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const parts = line.split(',');
    if (parts.length < 7) continue;
    const key = `${parts[0]} ${parts[1]}`;
    map.set(key, line);
  }
  return map;
}

function writeRows(csvPath, rowsByKey) {
  const keys = [...rowsByKey.keys()].sort();
  const out = [HEADER];
  for (const key of keys) out.push(rowsByKey.get(key));
  const content = `${out.join('\n')}\n`;
  const tmpPath = `${csvPath}.tmp`;
  writeFileSync(tmpPath, content, 'utf8');
  renameSync(tmpPath, csvPath);
  return keys.length;
}

function backupIfNeeded(csvPath) {
  if (!existsSync(csvPath)) return;
  try {
    const stat = statSync(csvPath);
    if (stat.size > 0) {
      copyFileSync(csvPath, `${csvPath}.bak`);
    }
  } catch {
    // ignore backup failures
  }
}

async function fetchBars(apiBase, apiKey, symbol, limit) {
  const url = new URL('/api/v1/bars/history', apiBase);
  url.searchParams.set('symbol', symbol);
  url.searchParams.set('timeframe', 'M1');
  url.searchParams.set('limit', String(limit));

  const resp = await fetch(url, {
    headers: {
      'X-API-Key': apiKey,
      'Content-Type': 'application/json',
    },
  });

  if (!resp.ok) {
    const body = await resp.text();
    throw new Error(`${resp.status} ${resp.statusText} ${body}`.trim());
  }

  const payload = await resp.json();
  return Array.isArray(payload.bars) ? payload.bars : [];
}

function symbolCandidates(symbol) {
  const normalized = String(symbol || '').toUpperCase();
  return API_SYMBOL_ALIASES[normalized] || [normalized];
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  opts.apiKey = resolveApiKey(opts.apiKey);

  if (!opts.apiKey) {
    throw new Error('Missing API key. Provide --api-key, set SIGNAL_API_ADMIN_KEY, or ensure kubectl secret signal-api-secret is accessible.');
  }

  let hasError = false;

  console.log(`Sync start: base=${opts.apiBase} symbols=${opts.symbols.join(',')} limit=${opts.limit}`);

  for (const symbol of opts.symbols) {
    const csvPath = csvPathForSymbol(symbol);
    try {
      let bars = [];
      let usedSymbol = symbol;
      for (const candidate of symbolCandidates(symbol)) {
        const fetched = await fetchBars(opts.apiBase, opts.apiKey, candidate, opts.limit);
        if (fetched.length > 0) {
          bars = fetched;
          usedSymbol = candidate;
          break;
        }
      }
      if (bars.length === 0) {
        console.log(`WARN ${symbol}: no bars from API`);
        if (opts.strict) hasError = true;
        continue;
      }

      const fileExisted = existsSync(csvPath);
      const fileSize = fileExisted ? (statSync(csvPath).size || 0) : 0;
      const rows = readExistingRows(csvPath);
      const before = rows.size;

      for (const bar of bars) {
        const csv = toCsvRow(bar);
        if (!csv) continue;
        rows.set(csv.key, csv.row);
      }

      const total = rows.size;
      // Safety guard 1: refuse to write if result would lose >10% of existing rows.
      // This catches silent read failures, empty API responses merged with empty CSVs, etc.
      if (before > 1000 && total < before * 0.9) {
        console.log(`SKIP ${symbol}: would write ${total} rows but CSV already has ${before} — refusing to shrink. Check API connectivity.`);
        continue;
      }
      // Safety guard 2: if file existed with data but readExistingRows returned 0 rows,
      // something is wrong (corruption, truncation, etc.). Refuse to overwrite unless forced.
      if (fileExisted && fileSize > 100 && before === 0 && !opts.force) {
        const hasBackup = existsSync(`${csvPath}.bak`);
        console.log(`WARN ${symbol}: CSV exists (${fileSize} bytes) but parsed 0 rows — possible corruption. ${hasBackup ? 'Backup exists.' : 'No backup.'} Refusing to overwrite. Use --force to override.`);
        hasError = true;
        continue;
      }

      // Create backup before overwriting any existing data
      if (before > 0) {
        backupIfNeeded(csvPath);
      }

      writeRows(csvPath, rows);
      const delta = total - before;
      const newest = bars[bars.length - 1]?.open_time || '';
      console.log(`OK   ${symbol}: api_symbol=${usedSymbol} api=${bars.length} rows total=${total} delta=${delta >= 0 ? `+${delta}` : delta} newest=${newest} file=${csvPath}`);
    } catch (error) {
      hasError = true;
      console.log(`ERROR ${symbol}: ${error.message}`);
    }
  }

  if (hasError) {
    process.exitCode = 1;
  }
}

main().catch((error) => {
  console.error(`FATAL: ${error.message}`);
  process.exit(1);
});
