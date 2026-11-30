import { Router } from 'express';
import { getDB } from '../db.js';
import { Interpreter } from '../pine/interpreter.js';
import { getMergedOhlcData } from '../services/merged-ohlc.js';

const router = Router();

// POST /api/pine/execute - Execute Pine script against OHLC data
router.post('/execute', async (req, res) => {
  try {
    const { code, instrument, timeframe, inputs, options, from, to, visibleRange } = req.body;

    if (!code) return res.status(400).json({ error: 'Code is required' });
    if (!instrument) return res.status(400).json({ error: 'Instrument is required' });

    const db = getDB();
    const normalizedInstrument = instrument.toUpperCase();
    const tf = timeframe || '1m';
    const requestedFrom = from || visibleRange?.from || null;
    const requestedTo = to || visibleRange?.to || null;
    const rangeFrom = parseDate(requestedFrom);
    const rangeTo = parseDate(requestedTo);

    if (requestedFrom && !rangeFrom) {
      return res.status(400).json({ error: 'Invalid from datetime' });
    }
    if (requestedTo && !rangeTo) {
      return res.status(400).json({ error: 'Invalid to datetime' });
    }

    let data = await getMergedOhlcData({
      db,
      instrument: normalizedInstrument,
      timeframe: tf,
      from: rangeFrom,
      to: rangeTo,
      limit: options?.loadLimit,
    });

    if (!data || data.length === 0) {
      return res.status(404).json({ error: 'No OHLC data found for this instrument' });
    }

    // Apply maxBars limit (take the last N bars so lookback still covers recent data)
    const maxBars = options?.maxBars;
    if (maxBars && maxBars > 0 && data.length > maxBars) {
      data = data.slice(data.length - maxBars);
    }

    // Execute Pine script with timeout guard
    const interpreter = new Interpreter();
    const startTime = Date.now();
    const TIMEOUT_MS = 60000; // 60s hard limit
    const interpreterOptions = {
      ...options,
      inputs: inputs || {},
      maxLogs: options?.maxLogs ?? 500,
    };

    const result = await Promise.race([
      Promise.resolve().then(() => interpreter.execute(code, data, interpreterOptions)),
      new Promise((_, reject) =>
        setTimeout(() => reject(new Error(`Execution timed out after ${TIMEOUT_MS / 1000}s (${data.length} bars). Use options.maxBars to reduce the dataset.`)), TIMEOUT_MS)
      )
    ]);
    const executionTime = Date.now() - startTime;

    res.json({
      success: true,
      instrument: normalizedInstrument,
      timeframe: tf,
      requestedRange: {
        from: rangeFrom ? rangeFrom.toISOString() : null,
        to: rangeTo ? rangeTo.toISOString() : null,
      },
      dataRange: {
        from: data[0]?.timestamp || null,
        to: data[data.length - 1]?.timestamp || null,
      },
      executionTime: `${executionTime}ms`,
      bars: data.length,
      ...result
    });
  } catch (err) {
    console.error('Pine execution error:', err);
    res.status(500).json({
      error: err.message,
      line: err.line || null
    });
  }
});

export default router;

function parseDate(value) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}
