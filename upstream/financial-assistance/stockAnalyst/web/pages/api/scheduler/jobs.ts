import type { NextApiRequest, NextApiResponse } from 'next';

let schedulerInstance: any = null;

export function setScheduler(scheduler: any) {
  schedulerInstance = scheduler;
}

export default function handler(req: NextApiRequest, res: NextApiResponse) {
  if (!schedulerInstance) {
    return res.status(503).json({ error: 'Scheduler not initialized' });
  }

  if (req.method !== 'GET') {
    return res.status(405).json({ error: 'Method not allowed' });
  }

  const jobId = req.query.jobId as string | undefined;

  try {
    if (jobId) {
      // Get specific job result
      const result = schedulerInstance.getJobResult(jobId);
      if (!result) {
        return res.status(404).json({ error: `Job not found: ${jobId}` });
      }
      return res.status(200).json({
        job: result,
      });
    } else {
      // Get all jobs and their results
      const jobs = schedulerInstance.getJobs();
      const results = jobs.map((job: any) => {
        const result = schedulerInstance.getJobResult(job.id);
        return {
          ...job,
          lastRun: result
            ? {
                status: result.status,
                duration: result.duration,
                completedAt: result.endTime.toISOString(),
                error: result.error,
              }
            : null,
        };
      });

      return res.status(200).json({
        jobs: results,
        count: results.length,
      });
    }
  } catch (error) {
    return res.status(500).json({
      error: error instanceof Error ? error.message : 'Unknown error',
    });
  }
}
