import { createRatiosStatementProvider } from '../datasources/providerFactory.js';
import { StatementSyncService } from '../services/statementSyncService.js';

export const runStatementsRatiosJob = async () => {
  const service = new StatementSyncService(createRatiosStatementProvider());
  return service.sync();
};
