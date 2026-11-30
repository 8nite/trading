import { createIncomeStatementProvider } from '../datasources/providerFactory.js';
import { StatementSyncService } from '../services/statementSyncService.js';

export const runStatementsIncomeJob = async () => {
  const service = new StatementSyncService(createIncomeStatementProvider());
  return service.sync();
};
