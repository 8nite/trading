import { createBalanceStatementProvider } from '../datasources/providerFactory.js';
import { StatementSyncService } from '../services/statementSyncService.js';

export const runStatementsBalanceJob = async () => {
  const service = new StatementSyncService(createBalanceStatementProvider());
  return service.sync();
};
