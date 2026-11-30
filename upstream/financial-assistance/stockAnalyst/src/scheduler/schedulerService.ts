import { mkdir, open as openFile, readFile, unlink } from 'fs/promises';
import path from 'path';
import cron from 'node-cron';
import { createLogger } from '../logger/index.js';
import { JobScheduler, JobDefinition, JobResult } from './jobScheduler.js';

const logger = createLogger({ component: 'SchedulerService' });

export interface SchedulerConfig {
  lockDir?: string;
  scheduleType?: 'manual' | 'interval' | 'cron';
  intervalMs?: number; // For 'interval' type
  cronExpression?: string; // For 'cron' type (not yet implemented)
}

export class SchedulerService {
  private scheduler: JobScheduler;
  private lockFile: string;
  private lockHandle: import('fs/promises').FileHandle | null = null;
  private isRunning = false;
  private nextRunTime: Date | null = null;
  private config: Required<SchedulerConfig>;
  private autoStartTimer: NodeJS.Timeout | null = null;
  private cronTask: ReturnType<typeof cron.schedule> | null = null;

  constructor(config?: SchedulerConfig) {
    this.scheduler = new JobScheduler();
    this.config = {
      lockDir: config?.lockDir ?? path.resolve(process.cwd(), 'data'),
      scheduleType: config?.scheduleType ?? 'manual',
      intervalMs: config?.intervalMs ?? 3600000, // 1 hour default
      cronExpression: config?.cronExpression ?? '0 3 * * *', // default: daily at 03:00 UTC
    };
    this.lockFile = path.join(this.config.lockDir, 'scheduler.lock');
  }

  /**
   * Register a job with the scheduler
   */
  registerJob(job: JobDefinition): void {
    this.scheduler.registerJob(job);
  }

  /**
   * Get execution plan (job dependency graph)
   */
  getExecutionPlan() {
    return this.scheduler.getExecutionPlan();
  }

  /**
   * Acquire lock to ensure only one instance runs.
   * Recovers stale locks (crashed process): otherwise one kill -9 wedges
   * every future trigger until the file is manually deleted.
   */
  private async acquireLock(): Promise<boolean> {
    try {
      await mkdir(path.dirname(this.lockFile), { recursive: true });
      this.lockHandle = await openFile(this.lockFile, 'wx');
      await this.lockHandle.write(
        JSON.stringify({
          pid: process.pid,
          hostname: require('os').hostname(),
          startedAt: new Date().toISOString(),
        }) + '\n',
      );
      logger.info({ lockFile: this.lockFile }, 'Acquired scheduler lock');
      return true;
    } catch (error) {
      const err = error as NodeJS.ErrnoException;
      if (err.code === 'EEXIST') {
        try {
          const raw = await readFile(this.lockFile, 'utf8');
          const info = JSON.parse(raw.split('\n')[0] || '{}') as { pid?: number; startedAt?: string };
          const pid = typeof info.pid === 'number' ? info.pid : null;
          const startedAt = typeof info.startedAt === 'string' ? Date.parse(info.startedAt) : NaN;
          const alive =
            pid !== null
              ? (() => {
                  try {
                    process.kill(pid, 0);
                    return true;
                  } catch {
                    return false;
                  }
                })()
              : false;
          const old = Number.isFinite(startedAt) ? Date.now() - startedAt > 6 * 60 * 60 * 1000 : false;
          if (!alive || old) {
            logger.warn({ lockFile: this.lockFile, pid }, 'Removing stale scheduler lock');
            await unlink(this.lockFile).catch(() => undefined);
            if (this.lockHandle) {
              await this.lockHandle.close().catch(() => undefined);
              this.lockHandle = null;
            }
            this.lockHandle = await openFile(this.lockFile, 'wx');
            await this.lockHandle.write(
              JSON.stringify({ pid: process.pid, startedAt: new Date().toISOString() }) + '\n',
            );
            logger.info({ lockFile: this.lockFile }, 'Acquired scheduler lock');
            return true;
          }
        } catch {
          // Can't validate the lock file — treat as active to be safe.
        }
        logger.warn(
          { lockFile: this.lockFile },
          'Another scheduler instance is running',
        );
        return false;
      }
      throw error;
    }
  }

  /**
   * Release lock
   */
  private async releaseLock(): Promise<void> {
    try {
      await this.lockHandle?.close();
      this.lockHandle = null;
      await unlink(this.lockFile).catch((error) => {
        const err = error as NodeJS.ErrnoException;
        if (err.code !== 'ENOENT') {
          throw error;
        }
      });
      logger.info({ lockFile: this.lockFile }, 'Released scheduler lock');
    } catch (error) {
      logger.error({ error }, 'Failed to release lock');
    }
  }

  /**
   * Start the scheduler with auto-run if configured
   */
  async start(): Promise<void> {
    logger.info({ scheduleType: this.config.scheduleType }, 'Starting scheduler service');

    if (this.config.scheduleType === 'interval') {
      this.scheduleInterval();
    } else if (this.config.scheduleType === 'cron') {
      this.scheduleCron();
    }

    logger.info('Scheduler service started');
  }

  /**
   * Schedule interval-based auto-run
   */
  private scheduleInterval(): void {
    const runScheduled = async () => {
      // Skip (don't error-spam) when the previous run overruns the interval.
      if (this.isRunning || this.scheduler.isRunning()) {
        logger.warn('Interval run skipped because scheduler is already running');
      } else {
        try {
          await this.trigger();
        } catch (error) {
          logger.error({ error }, 'Scheduled run failed');
        }
      }

      // Schedule next run
      this.nextRunTime = new Date(Date.now() + this.config.intervalMs);
      this.autoStartTimer = setTimeout(runScheduled, this.config.intervalMs);
    };

    // Schedule first run
    this.nextRunTime = new Date(Date.now() + this.config.intervalMs);
    this.autoStartTimer = setTimeout(runScheduled, this.config.intervalMs);

    logger.info(
      { intervalMs: this.config.intervalMs, nextRun: this.nextRunTime },
      'Scheduled interval-based runs',
    );
  }

  /**
   * Schedule cron-based auto-run
   */
  private scheduleCron(): void {
    if (!cron.validate(this.config.cronExpression)) {
      logger.error(
        { cronExpression: this.config.cronExpression },
        'Invalid cron expression; cron scheduling disabled',
      );
      return;
    }

    const runScheduled = async () => {
      if (this.isRunning || this.scheduler.isRunning()) {
        logger.warn('Cron run skipped because scheduler is already running');
        return;
      }

      try {
        await this.trigger();
      } catch (error) {
        logger.error({ error }, 'Scheduled cron run failed');
      }
    };

    this.cronTask = cron.schedule(this.config.cronExpression, runScheduled, {
      timezone: 'UTC',
    });

    this.nextRunTime = null; // next run is managed by node-cron

    logger.info(
      { cronExpression: this.config.cronExpression },
      'Scheduled cron-based runs',
    );
  }

  /**
   * Manually trigger a scheduler run
   */
  async trigger(): Promise<JobResult[]> {
    if (this.isRunning) {
      logger.warn('Scheduler is already running');
      throw new Error('Scheduler is already running');
    }

    if (this.scheduler.isRunning()) {
      logger.warn('Job scheduler is already running');
      throw new Error('Job scheduler is already running');
    }

    // Try to acquire lock
    const locked = await this.acquireLock();
    if (!locked) {
      throw new Error('Could not acquire scheduler lock - another instance is running');
    }

    this.isRunning = true;
    const startTime = new Date();

    try {
      logger.info('Triggering scheduler run');
      const results = await this.scheduler.run();
      const endTime = new Date();
      const duration = endTime.getTime() - startTime.getTime();

      // Log summary
      const successful = results.filter((r) => r.status === 'success').length;
      const failed = results.filter((r) => r.status === 'failed').length;
      const skipped = results.filter((r) => r.status === 'skipped').length;

      logger.info(
        {
          successful,
          failed,
          skipped,
          duration,
          completedAt: endTime.toISOString(),
        },
        'Scheduler run completed',
      );

      return results;
    } finally {
      this.isRunning = false;
      await this.releaseLock();
    }
  }

  /**
   * Stop the scheduler (cancel auto-run)
   */
  async stop(): Promise<void> {
    if (this.autoStartTimer) {
      clearTimeout(this.autoStartTimer);
      this.autoStartTimer = null;
    }
    if (this.cronTask) {
      this.cronTask.stop();
      this.cronTask = null;
    }
    await this.releaseLock();
    logger.info('Scheduler service stopped');
  }

  /**
   * Get current status
   */
  getStatus() {
    const jobs = this.scheduler.getJobs();
    const results = this.scheduler.getResults();

    return {
      isRunning: this.isRunning,
      jobCount: jobs.length,
      scheduleType: this.config.scheduleType,
      nextRunTime: this.nextRunTime?.toISOString() || null,
      lastResults: results.map((r) => ({
        jobId: r.jobId,
        jobName: r.jobName,
        status: r.status,
        duration: r.duration,
        completedAt: r.endTime.toISOString(),
      })),
    };
  }

  /**
   * Get specific job result
   */
  getJobResult(jobId: string): JobResult | undefined {
    return this.scheduler.getResult(jobId);
  }

  /**
   * Get execution plan (for visualization)
   */
  getJobs() {
    return this.scheduler.getJobs().map((j) => ({
      id: j.id,
      name: j.name,
      description: j.description,
      dependsOn: j.dependsOn || [],
    }));
  }
}
