import { spawn } from 'node:child_process';
import { createWriteStream } from 'node:fs';
import { mkdir, open as openFile, readFile, unlink } from 'node:fs/promises';
import path from 'node:path';
import { logger } from '../logger/index.js';

const JOBS_TO_RUN = ['symbols', 'prices', 'fundamentals', 'statements', 'reports'] as const;
type JobName = (typeof JOBS_TO_RUN)[number];

const timestampSuffix = () => new Date().toISOString().replace(/[:.]/g, '-');
const LOCK_FILE = path.resolve(process.cwd(), 'data', 'run-all.lock');
let lockHandle: import('node:fs/promises').FileHandle | null = null;

const acquireLock = async () => {
  await mkdir(path.dirname(LOCK_FILE), { recursive: true });
  try {
    lockHandle = await openFile(LOCK_FILE, 'wx');
    await lockHandle.write(`${JSON.stringify({ pid: process.pid, startedAt: new Date().toISOString() })}\n`);
    logger.info({ lockFile: LOCK_FILE }, 'Acquired run-all lock');
  } catch (error) {
    const err = error as NodeJS.ErrnoException;
    if (err.code === 'EEXIST') {
      // Handle stale locks (e.g., machine rebooted / process crashed).
      try {
        const raw = await readFile(LOCK_FILE, 'utf8');
        const info = JSON.parse(raw.split('\n')[0] || '{}') as { pid?: number; startedAt?: string };
        const pid = typeof info.pid === 'number' ? info.pid : null;
        const startedAt = typeof info.startedAt === 'string' ? Date.parse(info.startedAt) : NaN;
        const now = Date.now();

        const isAlive =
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

        const isOld = Number.isFinite(startedAt) ? now - startedAt > 6 * 60 * 60 * 1000 : false;

        if (!isAlive || isOld) {
          logger.warn({ lockFile: LOCK_FILE, pid, startedAt: info.startedAt }, 'Detected stale run-all lock; removing');
          await unlink(LOCK_FILE).catch(() => undefined);
          lockHandle = await openFile(LOCK_FILE, 'wx');
          await lockHandle.write(`${JSON.stringify({ pid: process.pid, startedAt: new Date().toISOString() })}\n`);
          logger.info({ lockFile: LOCK_FILE }, 'Acquired run-all lock');
          return;
        }
      } catch {
        // If we can't validate the lock file, treat it as active to be safe.
      }

      throw new Error(`Another run-all job is already running (lock: ${LOCK_FILE}).`);
    }
    throw error;
  }
};

const releaseLock = async () => {
  try {
    await lockHandle?.close();
  } finally {
    lockHandle = null;
    await unlink(LOCK_FILE).catch((error) => {
      const err = error as NodeJS.ErrnoException;
      if (err.code !== 'ENOENT') {
        throw error;
      }
    });
    logger.info({ lockFile: LOCK_FILE }, 'Released run-all lock');
  }
};

const runChildJob = async (job: JobName, cliEntrypoint: string, logDir: string) => {
  await mkdir(logDir, { recursive: true });
  const logFile = path.join(logDir, `${job}-${timestampSuffix()}.log`);
  const logStream = createWriteStream(logFile, { flags: 'a' });

  logger.info({ job, logFile }, 'Starting subjob');

  return new Promise<{ job: JobName; logFile: string }>((resolve, reject) => {
    const args = [...process.execArgv, cliEntrypoint, job];
    const child = spawn(process.execPath, args, {
      env: {
        ...process.env,
        STOCK_ANALYST_SUBJOB: job,
      },
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    const writeChunk = (chunk: Buffer) => {
      logStream.write(chunk);
    };

    child.stdout?.on('data', writeChunk);
    child.stderr?.on('data', writeChunk);

    child.on('error', (error) => {
      logStream.end(() => {
        logger.error({ job, err: error, logFile }, 'Subjob failed to spawn');
        reject(error);
      });
    });

    child.on('close', (code, signal) => {
      logStream.end(() => {
        if (code === 0) {
          logger.info({ job, logFile }, 'Subjob completed');
          resolve({ job, logFile });
        } else {
          const message =
            code !== null
              ? `Job "${job}" exited with code ${code}`
              : `Job "${job}" terminated via signal ${signal}`;
          const error = new Error(`${message}. See ${logFile} for details.`);
          logger.error({ job, code, signal, logFile }, 'Subjob failed');
          reject(error);
        }
      });
    });
  });
};

export const runAllJob = async () => {
  const cliEntrypoint = process.argv[1] ?? path.resolve(process.cwd(), 'dist/cli.js');
  const logDir = path.resolve(process.cwd(), 'logs');

  await acquireLock();
  try {
    // Data jobs can run in parallel, but reports must run AFTER them:
    // it scores prices/fundamentals/statements, so a concurrent run
    // scores pre-sync (stale) data and its top-10 filter can miss rows.
    const DATA_JOBS = ['symbols', 'prices', 'fundamentals', 'statements'] as const;
    const settledData = await Promise.allSettled(DATA_JOBS.map((job) => runChildJob(job, cliEntrypoint, logDir)));

    const failedData = settledData.filter((r) => r.status === 'rejected') as PromiseRejectedResult[];
    // Still run reports so a partial sync still produces scores, but surface data failures after.
    const reportsResult = await Promise.allSettled([runChildJob('reports', cliEntrypoint, logDir)]);

    const failures = [...failedData, ...reportsResult.filter((r) => r.status === 'rejected')] as PromiseRejectedResult[];
    if (failures.length > 0) {
      const messages = failures
        .map((failure) => (failure.reason instanceof Error ? failure.reason.message : String(failure.reason)))
        .join('; ');
      const error = new Error(`${failures.length} subjob(s) failed: ${messages}`);
      throw error;
    }

    const successes = [...settledData, ...reportsResult]
      .filter((result): result is PromiseFulfilledResult<{ job: JobName; logFile: string }> => result.status === 'fulfilled')
      .map((result) => result.value);

    logger.info({ results: successes }, 'All subjobs completed');
    return successes;
  } finally {
    await releaseLock();
  }
};
