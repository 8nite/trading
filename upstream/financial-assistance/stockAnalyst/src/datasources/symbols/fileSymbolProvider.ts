import fs from 'fs/promises';
import { SymbolProvider } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { createLogger } from '../../logger/index.js';

const isValidTicker = (ticker: string) => /^[A-Z0-9.-]{1,15}$/.test(ticker);

export class FileSymbolProvider implements SymbolProvider {
  public readonly id = 'file';
  private readonly logger = createLogger({ provider: 'file-symbol' });

  constructor(private readonly filePath: string, private readonly exchange = 'US') {}

  async fetchSymbols(): Promise<SymbolRecord[]> {
    this.logger.debug({ filePath: this.filePath }, 'Loading symbol file');
    const contents = await fs.readFile(this.filePath, 'utf-8');
    const lines = contents
      .split(/\r?\n/)
      .map((line) => line.trim().toUpperCase())
      .filter(Boolean)
      .filter((ticker) => !ticker.includes('^') && !ticker.includes(' '))
      .filter((ticker) => isValidTicker(ticker));

    const now = new Date().toISOString();
    const records: SymbolRecord[] = lines.map((ticker) => ({
      ticker,
      exchange: this.exchange,
      active: true,
      source: this.id,
      fetchedAt: now,
    }));
    this.logger.info({ count: records.length }, 'Loaded symbols from file');
    return records;
  }
}
