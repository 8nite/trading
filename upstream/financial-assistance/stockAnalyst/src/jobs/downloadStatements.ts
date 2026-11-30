import { DownloadStatementsService } from '../services/downloadStatementsService.js';

export const runDownloadStatementsJob = async () => {
  const service = new DownloadStatementsService();
  return service.sync();
};
