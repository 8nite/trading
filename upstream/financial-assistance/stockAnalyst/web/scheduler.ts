import { initializeScheduler, shutdownScheduler, getScheduler } from '../src/scheduler/initializeScheduler.js';
import { createLogger } from '../src/logger/index.js';

const logger = createLogger({ component: 'SchedulerOnly' });

const schedulerConfig = {
  scheduleType: (process.env.SCHEDULER_TYPE as 'manual' | 'interval' | 'cron') || 'interval',
  intervalHours: parseFloat(process.env.SCHEDULER_INTERVAL_HOURS || '1'),
  cronExpression: process.env.SCHEDULER_CRON_EXPRESSION || '0 3 * * *',
};

async function main() {
  logger.info(
    {
      scheduleType: schedulerConfig.scheduleType,
      intervalHours: schedulerConfig.intervalHours,
      cronExpression: schedulerConfig.cronExpression,
    },
    'Starting scheduler in standalone mode',
  );

  const scheduler = await initializeScheduler(schedulerConfig);
  const plan = scheduler.getExecutionPlan();
  logger.info(
    {
      jobCount: plan.length,
      executionPlan: plan.map((p) => ({
        jobName: p.jobName,
        dependsOn: p.dependsOn,
        canRunInParallel: p.canRunInParallel,
      })),
    },
    'Scheduler ready',
  );
}

const shutdown = async (signal: string) => {
  logger.info({ signal }, 'Shutting down scheduler');
  try {
    await shutdownScheduler();
  } finally {
    const running = getScheduler();
    if (running) {
      try {
        await running.stop();
      } catch (error) {
        logger.error({ error }, 'Error during scheduler stop');
      }
    }
    process.exit(0);
  }
};

process.on('SIGTERM', () => shutdown('SIGTERM'));
process.on('SIGINT', () => shutdown('SIGINT'));

main().catch((error) => {
  logger.error({ error }, 'Failed to start scheduler');
  process.exit(1);
});
