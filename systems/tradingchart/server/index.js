import express from 'express';
import cors from 'cors';
import dotenv from 'dotenv';
import { connectDB } from './db.js';
import ohlcRoutes from './routes/ohlc.js';
import scriptsRoutes from './routes/scripts.js';
import pineRoutes from './routes/pine.js';
import backtestRoutes from './routes/backtest.js';
import { startImportWatcher } from './services/import-watcher.js';

import { dirname, join } from 'path';
import { fileURLToPath } from 'url';

dotenv.config();

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

const app = express();
const PORT = process.env.PORT || 3000;

app.use(cors());
app.use(express.json({ limit: '50mb' }));

// Routes
app.use('/api/ohlc', ohlcRoutes);
app.use('/api/scripts', scriptsRoutes);
app.use('/api/pine', pineRoutes);
app.use('/api/backtest', backtestRoutes);

// Health check
app.get('/api/health', (req, res) => {
  res.json({ status: 'ok', timestamp: new Date().toISOString() });
});

// Serve frontend in production
app.use(express.static(join(__dirname, '../dist')));
app.get('*', (req, res) => {
  if (req.path.startsWith('/api')) return res.status(404).json({ error: 'API route not found' });
  res.sendFile(join(__dirname, '../dist/index.html'));
});

async function start() {
  try {
    await connectDB();
    await startImportWatcher();
    app.listen(PORT, () => {
      console.log(`Server running on http://localhost:${PORT}`);
    });
  } catch (err) {
    console.error('Failed to start server:', err);
    process.exit(1);
  }
}

start();
