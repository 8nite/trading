import { Router } from 'express';
import { readFile } from 'fs/promises';
import { Interpreter } from '../pine/interpreter.js';
import { loadCsvBars, listCsvSymbols } from '../services/csv-loader.js';
import { getMergedOhlcData } from '../services/merged-ohlc.js';
import { resolveSymbol, listAliases } from '../services/symbol-aliases.js';
import { getDB } from '../db.js';
import { aggregateBars } from '../services/timeframe-aggregator.js';

const router = Router();
const TIMEOUT_MS = 120_000;
const DEFAULT_WARMUP_BARS = 5000;

// GET /api/backtest/symbols — list symbols with CSV data available
router.get('/symbols', (_req, res) => {
  const symbols = listCsvSymbols().map(s => ({ symbol: s, aliases: listAliases(s) }));
  res.json({ symbols });
});

// POST /api/backtest
// Body: { symbol, from?, to?, scriptPath?, code?, inputs?, warmupBars?, maxLogs? }
router.post('/', async (req, res) => {
  try {
    const {
      symbol,
      from,
      to,
      scriptPath,
      code,
      inputs = {},
      warmupBars = DEFAULT_WARMUP_BARS,
      maxLogs = 500,
      timeframe = '1m',
    } = req.body;

    if (!symbol) return res.status(400).json({ error: 'symbol is required' });
    if (!scriptPath && !code) return res.status(400).json({ error: 'scriptPath or code is required' });

    const fromDate = from ? new Date(from) : null;
    const toDate   = to   ? new Date(to)   : null;
    if (from && isNaN(fromDate?.getTime())) return res.status(400).json({ error: 'invalid from date' });
    if (to   && isNaN(toDate?.getTime()))   return res.status(400).json({ error: 'invalid to date' });

    const scriptCode = code ?? await readFile(scriptPath, 'utf-8').catch(err => {
      const e = new Error(`Cannot read script at ${scriptPath}: ${err.message}`);
      e.status = 400;
      throw e;
    });

    const canonicalSymbol = resolveSymbol(symbol);

    // Load M1 bars from CSV (primary), resample to target timeframe in-memory
    let bars = await loadCsvBars(canonicalSymbol, fromDate, toDate, warmupBars);
    if (!bars || !bars.length) {
      const db = getDB();
      bars = await getMergedOhlcData({
        db,
        instrument: canonicalSymbol,
        timeframe: '1m',
        from: fromDate,
        to: toDate,
        limit: 500_000,
      });
    }
    if (timeframe !== '1m' && bars && bars.length) {
      bars = aggregateBars(bars, timeframe);
    }

    if (!bars || bars.length === 0) {
      return res.status(404).json({ error: `No OHLC data available for ${canonicalSymbol} (resolved from "${symbol}")` });
    }

    const dataFrom = bars[0].timestamp;
    const dataTo   = bars[bars.length - 1].timestamp;

    const interpreter = new Interpreter();
    const t0 = Date.now();
    const result = await Promise.race([
      Promise.resolve().then(() => interpreter.execute(scriptCode, bars, { inputs, maxLogs })),
      new Promise((_, reject) =>
        setTimeout(
          () => reject(new Error(`Backtest timed out after ${TIMEOUT_MS / 1000}s (${bars.length} bars)`)),
          TIMEOUT_MS
        )
      ),
    ]);
    const executionMs = Date.now() - t0;

    const perf = result.performance || {};

    res.json({
      success: true,
      symbol: canonicalSymbol,
      scriptPath: scriptPath || null,
      requestedRange: {
        from: fromDate ? fromDate.toISOString() : null,
        to:   toDate   ? toDate.toISOString()   : null,
      },
      dataRange: {
        from: dataFrom.toISOString(),
        to:   dataTo.toISOString(),
      },
      bars: bars.length,
      executionTime: `${executionMs}ms`,
      performance: perf,
      logs: (result.logs || []).slice(0, maxLogs),
    });
  } catch (err) {
    console.error('Backtest error:', err);
    res.status(err.status || 500).json({ error: err.message, line: err.line || null });
  }
});

export default router;
