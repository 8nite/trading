import { createReadStream, promises as fsp } from 'fs';
import { createInterface } from 'readline';
import { resolveSymbol } from './symbol-aliases.js';

const CSV_DIR = process.env.CSV_DATA_DIR || '/home/herbert/signal-algo-trade';

const CANONICAL_CSV_MAP = {
  XAUUSD:   `${CSV_DIR}/XAUUSD_GMT+0_NO-DST_M1.csv`,
  BTCUSD:   `${CSV_DIR}/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv`,
  USA500:   `${CSV_DIR}/USA_500_Index_GMT+0_NO-DST_M1.csv`,
  SPX500R:  `${CSV_DIR}/SPX500_RECENT_M1.csv`,
  SPX2025:  `${CSV_DIR}/SPX500_2025Q2_M1.csv`,
  SPXSHOCK: `${CSV_DIR}/SPX500_2025shock_M1.csv`,
  SPXMAY25: `${CSV_DIR}/SPX500_2025may_M1.csv`,
  SPXWK:      `${CSV_DIR}/SPX500_shockwk_M1.csv`,
  SPXPOST:    `${CSV_DIR}/SPX500_postshock_M1.csv`,
  SPX2026BUL:  `${CSV_DIR}/SPX500_2026bull_M1.csv`,
  XAUMAY26:    `${CSV_DIR}/XAUUSD_may2026_M1.csv`,
  BTCMAY26:    `${CSV_DIR}/BTCUSD_may2026_M1.csv`,
  DXMAY26:     `${CSV_DIR}/USDINDEX_may2026_M1.csv`,
  WTIMAY26:    `${CSV_DIR}/WTI_may2026_M1.csv`,
  WTI26:    `${CSV_DIR}/WTI_GMT+0_NO-DST_M1.csv`,
  USDINDEX: `${CSV_DIR}/US_Dollar_Index_GMT+0_NO-DST_M1.csv`,
  // WTI -> merged canonical series (2025 Dukascopy file + backfilled gap +
  // live 2026 file). Mission M1 (2026-08-23): upsert-only merge, originals
  // untouched; previous mapping pointed at the 2025-only file
  // US_Light_Crude_Oil_GMT+0_NO-DST_M1.csv (backup: csv-loader.js.pre-wti-merge-20260823).
  WTI:      `${CSV_DIR}/WTI_GMT+0_NO-DST_M1_merged.csv`,
  // Higher timeframe aggregates (for regime-filter and H1 strategy research)
  BTCUSDH1: `${CSV_DIR}/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_H1.csv`,
  USDINDEXH1:`${CSV_DIR}/US_Dollar_Index_GMT+0_NO-DST_H1.csv`,
};

export function getCsvPath(symbol) {
  return CANONICAL_CSV_MAP[resolveSymbol(symbol)] || null;
}

export function listCsvSymbols() {
  return Object.keys(CANONICAL_CSV_MAP);
}

/**
 * Load M1 bars from CSV.
 * Returns null if no CSV mapping exists for the symbol or the file is missing.
 * warmupBars: include this many extra bars before `from` for indicator warmup.
 */
export async function loadCsvBars(symbol, from = null, to = null, warmupBars = 0) {
  const csvPath = getCsvPath(resolveSymbol(symbol));
  if (!csvPath) return null;

  try {
    await fsp.access(csvPath);
  } catch {
    return null;
  }

  // Stream line-by-line to avoid loading the entire file into a string first
  const rl = createInterface({ input: createReadStream(csvPath), crlfDelay: Infinity });

  let headerSkipped = false;
  const allBars = [];

  for await (const line of rl) {
    const l = line.trim();
    if (!l) continue;
    if (!headerSkipped) { headerSkipped = true; continue; }

    const [date, time, open, high, low, close, vol] = l.split(',');
    const ts = new Date(date.replace(/\./g, '-') + 'T' + time + 'Z');
    if (isNaN(ts.getTime())) continue;

    // CSV is sorted ascending — once we're past `to` we can stop
    if (to && ts > to) break;

    allBars.push({ timestamp: ts, open: +open, high: +high, low: +low, close: +close, volume: +vol || 0, source: 'csv' });
  }

  if (!from && !warmupBars) return allBars;

  if (from) {
    const fromTime = from.getTime();
    const inRangeIdx = allBars.findIndex(b => b.timestamp.getTime() >= fromTime);
    if (inRangeIdx <= 0) return allBars;
    const start = warmupBars > 0 ? Math.max(0, inRangeIdx - warmupBars) : inRangeIdx;
    return allBars.slice(start);
  }

  // warmupBars only, no from
  return allBars.slice(Math.max(0, allBars.length - warmupBars));
}
