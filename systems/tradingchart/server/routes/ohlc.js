import { Router } from 'express';
import multer from 'multer';
import { getDB } from '../db.js';
import { importCsvBuffer } from '../services/csv-import.js';
import {
  getMergedOhlcData,
  getMergedOhlcRange,
  listMergedInstruments,
} from '../services/merged-ohlc.js';

const router = Router();
const upload = multer({ storage: multer.memoryStorage(), limits: { fileSize: 100 * 1024 * 1024 } });
const SUPPORTED_TIMEFRAMES = ['1m', '5m', '15m', '30m', '1h', '4h', '1d', '1w'];

// POST /api/ohlc/import - Import CSV OHLC data
router.post('/import', upload.single('file'), async (req, res) => {
  try {
    if (!req.file) {
      return res.status(400).json({ error: 'No file uploaded' });
    }

    const result = await importCsvBuffer({
      buffer: req.file.buffer,
      instrument: req.body.instrument || req.body.symbol,
      filename: req.file.originalname,
      db: getDB(),
    });

    res.json(result);
  } catch (err) {
    console.error('CSV import error:', err);
    const statusCode = isImportValidationError(err.message) ? 400 : 500;
    res.status(statusCode).json({ error: err.message });
  }
});

// GET /api/ohlc/:instrument/range - Get available datetime range for an instrument
router.get('/:instrument/range', async (req, res) => {
  try {
    const db = getDB();
    const instrument = req.params.instrument.toUpperCase();
    const range = await getMergedOhlcRange({ db, instrument });

    if (range.totalBars === 0) {
      return res.status(404).json({ error: 'No OHLC data found for this instrument' });
    }

    res.json({
      instrument: range.instrument,
      totalBars: range.totalBars,
      availableFrom: range.availableFrom,
      availableTo: range.availableTo,
      supportedTimeframes: SUPPORTED_TIMEFRAMES,
    });
  } catch (err) {
    console.error('OHLC range fetch error:', err);
    res.status(500).json({ error: err.message });
  }
});

// GET /api/ohlc/:instrument - Get OHLC data
router.get('/:instrument', async (req, res) => {
  try {
    const db = getDB();
    const instrument = req.params.instrument.toUpperCase();
    const timeframe = req.query.timeframe || '1m';
    const from = req.query.from ? new Date(req.query.from) : null;
    const to = req.query.to ? new Date(req.query.to) : null;
    const limit = parseInt(req.query.limit) || 10000;

    const data = await getMergedOhlcData({
      db,
      instrument,
      timeframe,
      from,
      to,
      limit,
    });

    res.json({ instrument, timeframe, count: data.length, data });
  } catch (err) {
    console.error('OHLC fetch error:', err);
    res.status(500).json({ error: err.message });
  }
});

// GET /api/ohlc - List instruments
router.get('/', async (req, res) => {
  try {
    const db = getDB();
    const instruments = await listMergedInstruments(db);
    res.json(instruments);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

function isImportValidationError(message = '') {
  return [
    'CSV file is empty',
    'Instrument/symbol is required',
    'No valid OHLC records found in CSV',
    'Only M1 source files are supported for import.',
  ].some((prefix) => message.startsWith(prefix));
}

export default router;
