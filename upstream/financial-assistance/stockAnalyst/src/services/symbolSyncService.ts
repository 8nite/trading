import { SymbolProvider } from '../datasources/symbols/types.js';
import { getSymbolCollection, upsertSymbol } from '../db/repositories.js';
import { createLogger } from '../logger/index.js';

export class SymbolSyncService {
  private readonly logger = createLogger({ service: 'symbol-sync' });

  constructor(private readonly provider: SymbolProvider) {}

  async sync({ pruneMissing = false }: { pruneMissing?: boolean } = {}) {
    this.logger.info({ provider: this.provider.id }, 'Starting symbol sync');
    const symbols = await this.provider.fetchSymbols();
    const incomingTickers = new Set(symbols.map((s) => s.ticker));
    let updated = 0;
    for (const symbol of symbols) {
      await upsertSymbol(symbol);
      updated += 1;
    }

    if (pruneMissing && this.provider.id !== 'mock') {
      const existing = await getSymbolCollection();
      const now = new Date().toISOString();
      let deactivated = 0;
      // Note: dot-form duplicates of the old dash→dot normalization (e.g.
      // BRK.B) are retired here too — the incoming set is dash-canonical, so
      // stale dot twins are simply "missing from latest source".
      for (const record of existing.data()) {
        if (record.active && !incomingTickers.has(record.ticker)) {
          await upsertSymbol({ ...record, active: false, fetchedAt: now });
          deactivated += 1;
        }
      }
      this.logger.info({ deactivated }, 'Deactivated symbols missing from latest source');
    }

    this.logger.info({ updated }, 'Symbol sync complete');
    return updated;
  }
}
