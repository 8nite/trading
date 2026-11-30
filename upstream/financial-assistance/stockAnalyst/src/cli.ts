#!/usr/bin/env node
import yargs from 'yargs';
import { hideBin } from 'yargs/helpers';
import { runAllJob } from './jobs/all.js';
import { runSymbolsJob } from './jobs/symbols.js';
import { runSymbolsRefreshJob } from './jobs/symbolsRefresh.js';
import { runCoordinateSymbolsJob } from './jobs/coordinateSymbols.js';
import { runPricesJob } from './jobs/prices.js';
import { runFundamentalsJob } from './jobs/fundamentals.js';
import { runFundamentalsBetaJob } from './jobs/fundamentalsBeta.js';
import { runFundamentalsPeJob } from './jobs/fundamentalsPe.js';
import { runFundamentalsPegJob } from './jobs/fundamentalsPeg.js';
import { runReportsJob } from './jobs/reports.js';
import { runStatementsJob } from './jobs/statements.js';
import { runStatementsRatiosJob } from './jobs/statementsRatios.js';
import { runStatementsCashFlowJob } from './jobs/statementsCashFlow.js';
import { runStatementsBalanceJob } from './jobs/statementsBalance.js';
import { runStatementsIncomeJob } from './jobs/statementsIncome.js';
import { runSequentialJob } from './jobs/sequential.js';
import { runDownloadStatementsJob } from './jobs/downloadStatements.js';
import { closeDb } from './db/index.js';
import { logger } from './logger/index.js';
import { appConfig } from './config/index.js';

const wrapCommand = (fn: () => Promise<unknown>) => async () => {
  try {
    const result = await fn();
    if (result !== undefined) {
      logger.info({ result }, 'Job completed');
    }
  } catch (error) {
    logger.error({ err: error }, 'Job failed');
    process.exitCode = 1;
  } finally {
    await closeDb();
  }
};

yargs(hideBin(process.argv))
  .scriptName('stock-analyst')
  .usage('$0 <cmd> [args]')
  .command('all:sequential', 'Run prices + fundamentals per symbol, then reports (single-threaded)', {}, wrapCommand(runSequentialJob))
  .command('all', 'Run all core jobs in parallel', {}, wrapCommand(runAllJob))
  .command('symbols', 'Sync exchange tickers', {}, wrapCommand(runSymbolsJob))
  .command('symbols:refresh', 'Refresh symbols from SEC and deactivate missing', {}, wrapCommand(runSymbolsRefreshJob))
  .command('coordinate-symbols', 'Analyze data gaps and create symbol assignments', {}, wrapCommand(runCoordinateSymbolsJob))
  .command('prices', 'Download historical candles', {}, wrapCommand(runPricesJob))
  .command('fundamentals', 'Fetch beta/PE/PEG data (all providers)', {}, wrapCommand(runFundamentalsJob))
  .command('fundamentals:beta', 'Update beta only (legacy Quamnet equivalent)', {}, wrapCommand(runFundamentalsBetaJob))
  .command('fundamentals:pe', 'Update PE only (legacy Money18 equivalent)', {}, wrapCommand(runFundamentalsPeJob))
  .command('fundamentals:peg', 'Update PEG/EPS growth only (legacy ETNet equivalent)', {}, wrapCommand(runFundamentalsPegJob))
  .command('download-statements', 'Download statement CSVs from Yahoo Finance', {}, wrapCommand(runDownloadStatementsJob))
  .command('statements', 'Fetch balance sheet, cash flow, and income data', {}, wrapCommand(runStatementsJob))
  .command('statements:ratios', 'Update ROE/EPS/margin series', {}, wrapCommand(runStatementsRatiosJob))
  .command('statements:cashflow', 'Update CFO/CFI/CFF series', {}, wrapCommand(runStatementsCashFlowJob))
  .command('statements:balance', 'Update balance sheet series', {}, wrapCommand(runStatementsBalanceJob))
  .command('statements:income', 'Update revenue/net income series', {}, wrapCommand(runStatementsIncomeJob))
  .command('reports', 'Run analysis rules and emit report', {}, wrapCommand(runReportsJob))
  .option('config', {
    type: 'string',
    describe: 'Reserved for future multi-config support',
  })
  .demandCommand(1)
  .strict()
  .help()
  .parse();

logger.debug({ config: appConfig }, 'Loaded configuration');
