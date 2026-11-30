import { createLogger } from '../logger/index.js';

export interface JobDefinition {
  id: string;
  name: string;
  description: string;
  handler: () => Promise<unknown>;
  dependsOn?: string[];
  retries?: number;
}

export interface JobResult {
  jobId: string;
  jobName: string;
  status: 'success' | 'failed' | 'skipped';
  startTime: Date;
  endTime: Date;
  duration: number;
  error?: string;
  result?: unknown;
}

export interface ExecutionPlan {
  jobId: string;
  jobName: string;
  dependsOn: string[];
  canRunInParallel: string[];
}

/**
 * Simple sequential job scheduler with timeout protection
 * Runs jobs one at a time, respecting dependencies
 */
export class JobScheduler {
  private logger = createLogger({ component: 'JobScheduler' });
  private jobs: Map<string, JobDefinition> = new Map();
  private results: Map<string, JobResult> = new Map();
  private running = false;

  /**
   * Register a job
   */
  registerJob(job: JobDefinition): void {
    if (this.jobs.has(job.id)) {
      this.logger.warn({ jobId: job.id }, 'Job already registered, overwriting');
    }
    this.jobs.set(job.id, job);
    this.logger.debug({ jobId: job.id, name: job.name }, 'Job registered');
  }

  /**
   * Build execution plan based on dependencies
   */
  private buildExecutionPlan(): ExecutionPlan[] {
    const plan: ExecutionPlan[] = [];
    const processed = new Set<string>();

    const visit = (jobId: string): void => {
      if (processed.has(jobId)) return;

      const job = this.jobs.get(jobId);
      if (!job) throw new Error(`Job not found: ${jobId}`);

      // Process dependencies first
      if (job.dependsOn) {
        for (const depId of job.dependsOn) {
          visit(depId);
        }
      }

      processed.add(jobId);

      // Find jobs that can run in parallel with this one
      const canRunInParallel = Array.from(this.jobs.values())
        .filter((j) => {
          if (j.id === jobId) return false;
          if (processed.has(j.id)) return false;
          if (j.dependsOn?.includes(jobId)) return false;
          return true;
        })
        .map((j) => j.id);

      plan.push({
        jobId,
        jobName: job.name,
        dependsOn: job.dependsOn || [],
        canRunInParallel,
      });
    };

    // Visit all jobs
    for (const jobId of this.jobs.keys()) {
      visit(jobId);
    }

    return plan;
  }

  /**
   * Get job dependency graph for visualization
   */
  getExecutionPlan(): ExecutionPlan[] {
    return this.buildExecutionPlan();
  }

  /**
   * Check if all dependencies are satisfied
   */
  private areDependenciesMet(jobId: string): boolean {
    const job = this.jobs.get(jobId);
    if (!job?.dependsOn) return true;

    return job.dependsOn.every((depId) => {
      const result = this.results.get(depId);
      return result?.status === 'success';
    });
  }

  /**
   * Execute a single job with explicit timeout and cleanup
   */
  private executeJobWithTimeout(
    handler: () => Promise<unknown>,
    timeoutMs: number = 600000,
  ): Promise<unknown> {
    let timeoutHandle: NodeJS.Timeout | null = null;
    let completed = false;

    const timeoutPromise = new Promise<never>((_, reject) => {
      timeoutHandle = setTimeout(() => {
        if (!completed) {
          reject(new Error(`Job timeout (${timeoutMs / 1000 / 60}min)`));
        }
      }, timeoutMs);
    });

    return Promise.race([
      handler()
        .then((result) => {
          completed = true;
          if (timeoutHandle) clearTimeout(timeoutHandle);
          return result;
        })
        .catch((error) => {
          completed = true;
          if (timeoutHandle) clearTimeout(timeoutHandle);
          throw error;
        }),
      timeoutPromise,
    ]);
  }

  /**
   * Run all registered jobs sequentially with dependency management
   */
  async run(): Promise<JobResult[]> {
    if (this.running) {
      throw new Error('Scheduler is already running');
    }

    this.running = true;
    this.results.clear();
    const overallStartTime = new Date();

    try {
      this.logger.info(
        { jobCount: this.jobs.size },
        'Starting job scheduler',
      );

      const plan = this.getExecutionPlan();

      // Execute jobs respecting dependencies
      for (const step of plan) {
        const job = this.jobs.get(step.jobId);
        if (!job) continue;

        // Check if dependencies are met
        if (!this.areDependenciesMet(step.jobId)) {
          this.logger.warn(
            { jobId: step.jobId, jobName: step.jobName },
            'Skipping job due to failed dependencies',
          );

          this.results.set(step.jobId, {
            jobId: step.jobId,
            jobName: step.jobName,
            status: 'skipped',
            startTime: new Date(),
            endTime: new Date(),
            duration: 0,
            error: 'Dependencies not met',
          });
          continue;
        }

        // Execute job
        const startTime = new Date();
        this.logger.info({ jobId: job.id, jobName: job.name }, 'Starting job');

        let result: JobResult;

        try {
          const jobResult = await this.executeJobWithTimeout(job.handler);
          const endTime = new Date();

          result = {
            jobId: job.id,
            jobName: job.name,
            status: 'success',
            startTime,
            endTime,
            duration: endTime.getTime() - startTime.getTime(),
            result: jobResult,
          };

          this.logger.info(
            {
              jobId: result.jobId,
              jobName: result.jobName,
              duration: result.duration,
            },
            'Job completed successfully',
          );
        } catch (error) {
          const endTime = new Date();
          const errorMsg = error instanceof Error ? error.message : String(error);

          result = {
            jobId: job.id,
            jobName: job.name,
            status: 'failed',
            startTime,
            endTime,
            duration: endTime.getTime() - startTime.getTime(),
            error: errorMsg,
          };

          this.logger.error(
            {
              jobId: result.jobId,
              jobName: result.jobName,
              error: errorMsg,
              duration: result.duration,
            },
            'Job failed',
          );
        }

        this.results.set(step.jobId, result);
      }

      const overallEndTime = new Date();
      const overallDuration = overallEndTime.getTime() - overallStartTime.getTime();

      // Log summary
      const results = Array.from(this.results.values());
      const successful = results.filter((r) => r.status === 'success').length;
      const failed = results.filter((r) => r.status === 'failed').length;
      const skipped = results.filter((r) => r.status === 'skipped').length;

      this.logger.info(
        {
          totalJobs: results.length,
          successful,
          failed,
          skipped,
          overallDuration,
        },
        'Job scheduler completed',
      );

      return results;
    } finally {
      this.running = false;
    }
  }

  /**
   * Get current run results
   */
  getResults(): JobResult[] {
    return Array.from(this.results.values());
  }

  /**
   * Get result for a specific job
   */
  getResult(jobId: string): JobResult | undefined {
    return this.results.get(jobId);
  }

  /**
   * Check if scheduler is currently running
   */
  isRunning(): boolean {
    return this.running;
  }

  /**
   * Get registered jobs
   */
  getJobs(): JobDefinition[] {
    return Array.from(this.jobs.values());
  }
}
