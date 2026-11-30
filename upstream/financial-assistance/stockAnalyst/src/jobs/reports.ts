import { AnalysisService } from '../services/analysisService.js';
import { getAnalysisCollection } from '../db/repositories.js';
import { logger } from '../logger/index.js';

export const runReportsJob = async () => {
  const startedAtMs = Date.now();
  const service = new AnalysisService();
  const analyzed = await service.run();
  const analysisCollection = await getAnalysisCollection();
  const top = analysisCollection
    .data()
    .filter((row) => (row.updatedAt ? Date.parse(row.updatedAt) >= startedAtMs : false))
    .sort((a, b) => (b.score ?? 0) - (a.score ?? 0))
    .slice(0, 10);

  logger.info({ analyzed, top, startedAt: new Date(startedAtMs).toISOString() }, 'Analysis report ready');
  return { analyzed, top, startedAt: new Date(startedAtMs).toISOString() };
};
