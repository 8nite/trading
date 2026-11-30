import { createCashFlowStatementProvider } from '../datasources/providerFactory.js';
import { StatementSyncService } from '../services/statementSyncService.js';

export const runStatementsCashFlowJob = async () => {
  const service = new StatementSyncService(createCashFlowStatementProvider());
  return service.sync();
};
