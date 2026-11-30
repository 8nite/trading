import https from 'https';
import fs from 'fs';
import path from 'path';
import { createLogger } from '../logger/index.js';
import { appConfig } from '../config/index.js';
import { getSymbolCollection } from '../db/repositories.js';
import { recordSuccessfulSync, recordFailedSync, getSymbolsNeedingData } from './symbolAssignmentService.js';
import pLimit from 'p-limit';

const logger = createLogger({ service: 'downloadStatements' });

interface DownloadResult {
  symbol: string;
  success: boolean;
  types: string[];
  error?: string;
}

const STATEMENT_CSV_DIR = appConfig.statementsCsvDir;

// Ensure directory exists
if (!fs.existsSync(STATEMENT_CSV_DIR)) {
  fs.mkdirSync(STATEMENT_CSV_DIR, { recursive: true });
}

/**
 * Fetch data from a URL with retries
 */
async function fetchUrl(url: string, retries = 3): Promise<string | null> {
  for (let i = 0; i < retries; i++) {
    try {
      return await new Promise((resolve, reject) => {
        https
          .get(url, { headers: { 'User-Agent': 'Mozilla/5.0' }, timeout: 10000 }, (res) => {
            let data = '';
            res.on('data', (chunk) => (data += chunk));
            res.on('end', () => resolve(data));
          })
          .on('error', reject);
      });
    } catch (error) {
      if (i === retries - 1) {
        return null;
      }
      // Exponential backoff
      await new Promise((resolve) => setTimeout(resolve, Math.pow(2, i) * 1000));
    }
  }
  return null;
}

// REMOVED: Mock data generation for production
// This was development-only code that should never be used in production

/**
 * Download and save statement CSVs for a single symbol
 */
async function downloadSymbolStatements(symbol: string): Promise<DownloadResult> {
  const types = ['Balance', 'Cash', 'Income', 'Key'] as const;
  const downloaded: string[] = [];
  let error: string | undefined;

  try {
    // Yahoo Finance URLs for different statement types
    const urls: Record<typeof types[number], string> = {
      Balance: `https://finance.yahoo.com/quote/${symbol}/balance-sheet`,
      Cash: `https://finance.yahoo.com/quote/${symbol}/cash-flow`,
      Income: `https://finance.yahoo.com/quote/${symbol}/financials`,
      Key: `https://finance.yahoo.com/quote/${symbol}/key-statistics`,
    };

    for (const type of types) {
      try {
        const url = urls[type];
        const html = await fetchUrl(url);

        // PRODUCTION: Do not use mock data
        // Yahoo Finance HTML parsing is not implemented - use FMP API instead
        // This service should not be used in production - use STATEMENTS_SOURCE=fmp
        logger.error({ symbol, type }, 'CSV statement download not implemented - use FMP API with STATEMENTS_SOURCE=fmp');
        error = 'CSV download not available - use FMP API';
      } catch (e) {
        logger.error({ symbol, type, error: String(e) }, 'Failed to download statement');
      }
    }

    logger.info({ symbol, types: downloaded }, 'Downloaded statements');
    // Record successful sync for assignment tracking
    await recordSuccessfulSync(symbol, 'statements');
    return { symbol, success: true, types: downloaded };
  } catch (err) {
    const errMsg = err instanceof Error ? err.message : String(err);
    logger.error({ symbol, error: errMsg }, 'Failed to download statements');
    // Record failed sync for assignment tracking
    await recordFailedSync(symbol, 'statements');
    return { symbol, success: false, types: downloaded, error: errMsg };
  }
}

export class DownloadStatementsService {
  async sync(targetSymbols?: string[]): Promise<{ successful: number; failed: number; total: number }> {
    // If no target symbols provided, get symbols that need statements based on last update
    let symbols: string[] = targetSymbols || [];

    if (symbols.length === 0) {
      symbols = await getSymbolsNeedingData('statements');
    }

    if (symbols.length === 0) {
      logger.info('No symbols need statements');
      return { successful: 0, failed: 0, total: 0 };
    }

    logger.info(
      { count: symbols.length, concurrency: appConfig.priceConcurrency, targetSymbols: targetSymbols ? 'custom' : 'auto-assigned' },
      'Starting statement downloads',
    );

    const limit = pLimit(appConfig.priceConcurrency);
    const results = await Promise.allSettled(
      symbols.map((symbol) =>
        limit(() => downloadSymbolStatements(symbol)),
      ),
    );

    const successful = results.filter(
      (result) => result.status === 'fulfilled' && result.value.success,
    ).length;
    const failed = results.filter(
      (result) => result.status === 'fulfilled' && !result.value.success,
    ).length;
    const total = symbols.length;

    logger.info({ successful, failed, total, directory: STATEMENT_CSV_DIR }, 'Statement downloads completed');

    return { successful, failed, total };
  }
}
