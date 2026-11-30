import { config as loadEnv } from 'dotenv';
import fs from 'fs';
import path from 'path';
import { z } from 'zod';

const findProjectRoot = () => {
  let currentDir = __dirname;
  for (let i = 0; i < 10; i += 1) {
    const packageJsonPath = path.join(currentDir, 'package.json');
    if (fs.existsSync(packageJsonPath)) {
      return currentDir;
    }
    const parentDir = path.dirname(currentDir);
    if (parentDir === currentDir) break;
    currentDir = parentDir;
  }
  return process.cwd();
};

const projectRoot = findProjectRoot();
loadEnv({ path: path.join(projectRoot, '.env') });

const envSchema = z.object({
  SYMBOL_SOURCE: z.enum(['file', 'sec', 'mock']).default('file'),
  PRICE_SOURCE: z.enum(['stooq', 'fmp', 'yahoo', 'alphavantage', 'polygon', 'tiingo']).default('tiingo'),
  PRICE_SYMBOLS: z.string().optional(),
  FUNDAMENTALS_SOURCE: z.enum(['fmp', 'yahoo', 'mock', 'alphavantage', 'polygon', 'tiingo', 'finnhub', 'multi']).default('polygon'),
  FUNDAMENTALS_SYMBOLS: z.string().optional(),
  STATEMENTS_SOURCE: z.enum(['fmp', 'csv', 'edgar']).default('edgar'),
  SYMBOL_FILE: z.string().default('StockAnalyzerUS-reference-only/StockAnalyzer/bin/Debug/stockslist'),
  DB_PATH: z.string().default('./data/stock-analyst.sqlite'),
  STATEMENTS_CSV_DIR: z.string().default('./data/statement-csv'),
  SYMBOL_CONCURRENCY: z.coerce.number().int().min(1).default(4),
  PRICE_CONCURRENCY: z.coerce.number().int().min(1).default(4),
  PRICE_INTERVAL: z.enum(['monthly', 'quarterly']).default('quarterly'),
  PRICE_BATCH_SIZE: z.coerce.number().int().min(1).optional(),
  FUNDAMENTALS_CONCURRENCY: z.coerce.number().int().min(1).default(1),
  REQUEST_TIMEOUT_MS: z.coerce.number().int().min(1000).default(10000),
  PRICE_REQUEST_DELAY_MS: z.coerce.number().int().min(0).default(2500),
  ALPHAVANTAGE_MIN_INTERVAL_MS: z.coerce.number().int().min(0).default(12000),
  FUNDAMENTALS_REQUEST_DELAY_MS: z.coerce.number().int().min(0).default(2500),
  PRICES_JOB_TIMEOUT_MS: z.coerce.number().int().min(60_000).default(3 * 60 * 60 * 1000),
  MAX_RETRIES: z.coerce.number().int().min(0).default(2),
  ANALYSIS_LOOKBACK_DAYS: z.coerce.number().int().min(30).default(180),
  // When a rule only passes due to the "allow 1 outlier year" relaxation, award partial points.
  // 1.0 = no penalty, 0.9 = mild penalty, 0.5 = strong penalty.
  ANALYSIS_RELAXED_WEIGHT: z.coerce.number().min(0).max(1).default(0.9),
  STATEMENTS_SYNC_LIMIT: z.coerce.number().int().min(1).max(8802).optional(),
  LOG_LEVEL: z.enum(['debug', 'info', 'warn', 'error']).default('info'),
  FMP_API_KEY: z.string().optional(),
  ALPHA_VANTAGE_KEY: z.string().optional(),
  FINNHUB_API_KEY: z.string().optional(),
  YAHOO_COOKIE: z.string().optional(),
  YAHOO_CRUMB: z.string().optional(),
  POLYGON_API_KEY: z.string().optional(),
  TIINGO_API_KEY: z.string().optional(),
});

const env = envSchema.parse(process.env);

const parseSymbols = (value?: string | null) =>
  (value ? value.split(',').map((ticker) => ticker.trim().toUpperCase()).filter(Boolean) : []);

const resolveFromProjectRoot = (value: string) => (path.isAbsolute(value) ? value : path.resolve(projectRoot, value));

export const appConfig = {
  symbolSource: env.SYMBOL_SOURCE,
  priceSource: env.PRICE_SOURCE,
  priceSymbols: parseSymbols(env.PRICE_SYMBOLS),
  fundamentalsSource: env.FUNDAMENTALS_SOURCE,
  fundamentalsSymbols: parseSymbols(env.FUNDAMENTALS_SYMBOLS),
  symbolFile: resolveFromProjectRoot(env.SYMBOL_FILE),
  dbPath: resolveFromProjectRoot(env.DB_PATH),
  symbolConcurrency: env.SYMBOL_CONCURRENCY,
  priceConcurrency: env.PRICE_CONCURRENCY,
  priceInterval: env.PRICE_INTERVAL,
  priceBatchSize: env.PRICE_BATCH_SIZE,
  fundamentalsConcurrency: env.FUNDAMENTALS_CONCURRENCY,
  requestTimeoutMs: env.REQUEST_TIMEOUT_MS,
  priceRequestDelayMs: env.PRICE_REQUEST_DELAY_MS,
  fundamentalsRequestDelayMs: env.FUNDAMENTALS_REQUEST_DELAY_MS,
  pricesJobTimeoutMs: env.PRICES_JOB_TIMEOUT_MS,
  maxRetries: env.MAX_RETRIES,
  analysisLookbackDays: env.ANALYSIS_LOOKBACK_DAYS,
  analysisRelaxedWeight: env.ANALYSIS_RELAXED_WEIGHT,
  statementsSyncLimit: env.STATEMENTS_SYNC_LIMIT,
  logLevel: env.LOG_LEVEL,
  fmpApiKey: env.FMP_API_KEY,
  alphaVantageKey: env.ALPHA_VANTAGE_KEY,
  finnhubApiKey: env.FINNHUB_API_KEY,
  alphaVantageMinIntervalMs: env.ALPHAVANTAGE_MIN_INTERVAL_MS,
  yahooCookie: env.YAHOO_COOKIE,
  yahooCrumb: env.YAHOO_CRUMB,
  polygonApiKey: env.POLYGON_API_KEY,
  tiingoApiKey: env.TIINGO_API_KEY,
  statementsSource: env.STATEMENTS_SOURCE,
  statementsCsvDir: resolveFromProjectRoot(env.STATEMENTS_CSV_DIR),
} as const;

export type AppConfig = typeof appConfig;
export type PriceInterval = (typeof env)['PRICE_INTERVAL'];
