import type { IncomingMessage, ServerResponse } from 'http';
import { createServer } from 'http';
import { parse, fileURLToPath } from 'url';
import fs from 'fs';
import path from 'path';
import next from 'next';
import { initializeScheduler, getScheduler } from '../dist/scheduler/initializeScheduler.js';
import { setScheduler as setSchedulerStatus } from './pages/api/scheduler/status.js';
import { setScheduler as setSchedulerJobs } from './pages/api/scheduler/jobs.js';
import { createLogger } from '../dist/logger/index.js';

const logger = createLogger({ component: 'NextServer' });
const enableScheduler = process.env.ENABLE_SCHEDULER === 'true';

const dev = process.env.NODE_ENV !== 'production';
const webDir = path.dirname(fileURLToPath(import.meta.url));
const app = next({ dev, dir: webDir });
const handle = app.getRequestHandler();

const staticRoot = path.join(webDir, '.next', 'static');
const contentTypeFor = (filePath: string) => {
  if (filePath.endsWith('.js')) return 'application/javascript; charset=UTF-8';
  if (filePath.endsWith('.json')) return 'application/json; charset=UTF-8';
  if (filePath.endsWith('.css')) return 'text/css; charset=UTF-8';
  if (filePath.endsWith('.map')) return 'application/json; charset=UTF-8';
  if (filePath.endsWith('.woff2')) return 'font/woff2';
  if (filePath.endsWith('.woff')) return 'font/woff';
  if (filePath.endsWith('.ttf')) return 'font/ttf';
  if (filePath.endsWith('.png')) return 'image/png';
  if (filePath.endsWith('.jpg') || filePath.endsWith('.jpeg')) return 'image/jpeg';
  if (filePath.endsWith('.svg')) return 'image/svg+xml';
  return 'application/octet-stream';
};

const tryServeNextStatic = (req: IncomingMessage, res: ServerResponse, pathname: string) => {
  if (!pathname.startsWith('/_next/static/')) return false;
  const rel = pathname.slice('/_next/static/'.length);
  const resolved = path.resolve(staticRoot, rel);
  if (!resolved.startsWith(staticRoot)) return false;
  try {
    const stat = fs.statSync(resolved);
    if (!stat.isFile()) return false;
    res.statusCode = 200;
    res.setHeader('Content-Type', contentTypeFor(resolved));
    res.setHeader('Cache-Control', 'public, max-age=31536000, immutable');
    res.setHeader('Content-Length', String(stat.size));
    fs.createReadStream(resolved).pipe(res);
    return true;
  } catch {
    return false;
  }
};

// Configuration for scheduler
const schedulerConfig = {
  scheduleType: (process.env.SCHEDULER_TYPE as 'manual' | 'interval' | 'cron') || 'interval',
  intervalHours: parseFloat(process.env.SCHEDULER_INTERVAL_HOURS || '1'),
  cronExpression: process.env.SCHEDULER_CRON_EXPRESSION || '0 3 * * *',
};

app.prepare().then(async () => {
  if (enableScheduler) {
    try {
      // Initialize scheduler
      logger.info('Initializing scheduler...');
      const scheduler = await initializeScheduler(schedulerConfig);

      // Expose scheduler to API routes
      setSchedulerStatus(scheduler);
      setSchedulerJobs(scheduler);

      logger.info('Scheduler initialized and ready');

      // Show execution plan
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
        'Job execution plan',
      );
    } catch (error) {
      logger.error({ error }, 'Failed to initialize scheduler');
      process.exit(1);
    }
  } else {
    logger.info('Scheduler disabled (set ENABLE_SCHEDULER=true to enable jobs)');
  }

  // Start HTTP server
  const port = parseInt(process.env.PORT || '3000', 10);
  const hostname = process.env.HOSTNAME || 'localhost';

  const server = createServer(async (req, res) => {
    try {
      const parsedUrl = parse(req.url || '/', true);
      const pathname = parsedUrl.pathname || '/';
      if (tryServeNextStatic(req, res, pathname)) return;
      await handle(req, res, parsedUrl);
    } catch (err) {
      logger.error({ error: err }, 'Error handling request');
      res.statusCode = 500;
      res.end('internal server error');
    }
  });

  server.listen(port, hostname, () => {
    logger.info({ port, hostname }, 'Server listening');
  });

  // Graceful shutdown
  const shutdown = async (signal: string) => {
    logger.info({ signal }, 'Received shutdown signal');
    const scheduler = getScheduler();
    if (scheduler) {
      try {
        await scheduler.stop();
      } catch (error) {
        logger.error({ error }, 'Error stopping scheduler');
      }
    }
    server.close(() => {
      logger.info('Server closed');
      process.exit(0);
    });
  };

  process.on('SIGTERM', () => shutdown('SIGTERM'));
  process.on('SIGINT', () => shutdown('SIGINT'));
});
