import pino from 'pino';
import { appConfig } from '../config/index.js';

const destination = pino.destination({ sync: false });

const baseLogger = pino(
  {
    level: appConfig.logLevel,
    base: {},
    timestamp: pino.stdTimeFunctions.isoTime,
  },
  destination,
);

export type Logger = typeof baseLogger;

export const logger = baseLogger;

export const createLogger = (bindings: pino.Bindings) => baseLogger.child(bindings);
