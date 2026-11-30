import {
  createRatiosStatementProvider,
  createCashFlowStatementProvider,
  createBalanceStatementProvider,
  createIncomeStatementProvider,
} from '../datasources/providerFactory.js';
import { StatementSyncService } from '../services/statementSyncService.js';

export const runStatementsJob = async () => {
  const providers = [
    createRatiosStatementProvider(),
    createCashFlowStatementProvider(),
    createBalanceStatementProvider(),
    createIncomeStatementProvider(),
  ];
  const results = [];
  for (const provider of providers) {
    const service = new StatementSyncService(provider);
    results.push(await service.sync());
  }
  return results;
};
