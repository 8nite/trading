import { SchedulerService } from './schedulerService.js';
import { runSymbolsJob } from '../jobs/symbols.js';
import { runCoordinateSymbolsJob } from '../jobs/coordinateSymbols.js';
import { runPricesJob } from '../jobs/prices.js';
import { runFundamentalsJob } from '../jobs/fundamentals.js';
import { runDownloadStatementsJob } from '../jobs/downloadStatements.js';
import { runStatementsJob } from '../jobs/statements.js';
import { runReportsJob } from '../jobs/reports.js';
import { createLogger } from '../logger/index.js';

const logger = createLogger({ component: 'SchedulerInit' });

let schedulerInstance: SchedulerService | null = null;

/**
 * Initialize the job scheduler with all registered jobs
 */
export async function initializeScheduler(
  config?: {
    scheduleType?: 'manual' | 'interval' | 'cron';
    intervalHours?: number;
    cronExpression?: string;
  },
): Promise<SchedulerService> {
  if (schedulerInstance) {
    logger.warn('Scheduler already initialized, returning existing instance');
    return schedulerInstance;
  }

  logger.info('Initializing job scheduler');

  const schedulerConfig = {
    scheduleType: config?.scheduleType ?? 'manual',
    intervalMs: (config?.intervalHours ?? 1) * 3600000,
    ...(config?.cronExpression ? { cronExpression: config.cronExpression } : {}),
  };

  schedulerInstance = new SchedulerService(schedulerConfig);

  // Register jobs with dependencies
  // Note: Jobs are executed in dependency order
  // 1. symbols (no deps) - loads all tickers
  // 2. coordinate-symbols (depends on symbols) - determines what data is stale
  // 3. prices, fundamentals, download-statements (depend on coordinate-symbols) - parallel
  // 4. statements (depends on download-statements)
  // 5. reports (depends on statements, fundamentals)

  schedulerInstance.registerJob({
    id: 'symbols',
    name: 'Load Symbols',
    description: 'Load stock symbols from file',
    handler: runSymbolsJob,
    retries: 2,
  });

  schedulerInstance.registerJob({
    id: 'coordinate-symbols',
    name: 'Coordinate Symbols',
    description: 'Determine which symbols need which data based on last update',
    handler: runCoordinateSymbolsJob,
    dependsOn: ['symbols'],
    retries: 1,
  });

  schedulerInstance.registerJob({
    id: 'prices',
    name: 'Download Prices',
    description: 'Download historical price candles for stale symbols',
    handler: runPricesJob,
    dependsOn: ['coordinate-symbols'],
    retries: 1,
  });

  schedulerInstance.registerJob({
    id: 'fundamentals',
    name: 'Fetch Fundamentals',
    description: 'Fetch PE, Beta, PEG metrics for stale symbols',
    handler: runFundamentalsJob,
    dependsOn: ['coordinate-symbols'],
    retries: 1,
  });

  schedulerInstance.registerJob({
    id: 'download-statements',
    name: 'Download Statements',
    description: 'Download financial statement CSVs for stale symbols',
    handler: runDownloadStatementsJob,
    dependsOn: ['coordinate-symbols'],
    retries: 1,
  });

  schedulerInstance.registerJob({
    id: 'statements',
    name: 'Load Statements',
    description: 'Load statement data from CSVs into database',
    handler: runStatementsJob,
    dependsOn: ['download-statements'],
    retries: 2,
  });

  schedulerInstance.registerJob({
    id: 'reports',
    name: 'Generate Reports',
    description: 'Run analysis rules and generate scoring',
    handler: runReportsJob,
    dependsOn: ['statements', 'fundamentals'],
    retries: 1,
  });

  logger.info(
    {
      scheduleType: schedulerConfig.scheduleType,
      intervalMs: schedulerConfig.intervalMs,
      jobCount: 7,
    },
    'Scheduler initialized with 7 jobs',
  );

  // Start the scheduler (will set up auto-run if configured)
  await schedulerInstance.start();

  // Trigger first run immediately in background (don't wait for it)
  logger.info('Triggering first job run in background...');
  schedulerInstance.trigger().catch((error) => {
    logger.error({ error }, 'First job run failed');
  });

  return schedulerInstance;
}

/**
 * Get the scheduler instance
 */
export function getScheduler(): SchedulerService | null {
  return schedulerInstance;
}

/**
 * Shutdown the scheduler
 */
export async function shutdownScheduler(): Promise<void> {
  if (schedulerInstance) {
    await schedulerInstance.stop();
    schedulerInstance = null;
    logger.info('Scheduler shutdown');
  }
}
