import type { NextApiRequest, NextApiResponse } from 'next';

// Placeholder - will be populated when scheduler is initialized
let schedulerInstance: any = null;

export function setScheduler(scheduler: any) {
  schedulerInstance = scheduler;
}

export default function handler(req: NextApiRequest, res: NextApiResponse) {
  if (!schedulerInstance) {
    return res.status(503).json({ error: 'Scheduler not initialized' });
  }

  if (req.method === 'GET') {
    const status = schedulerInstance.getStatus();
    return res.status(200).json({
      status,
      execution_plan: schedulerInstance.getExecutionPlan(),
    });
  }

  if (req.method === 'POST' && req.query.action === 'trigger') {
    // Trigger scheduler run
    schedulerInstance
      .trigger()
      .then((results: any) => {
        res.status(200).json({
          message: 'Scheduler triggered',
          results,
        });
      })
      .catch((error: any) => {
        res.status(400).json({
          error: error.message,
        });
      });
    return;
  }

  res.status(405).json({ error: 'Method not allowed' });
}
