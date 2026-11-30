export type ClientQuote = { last: number; date?: string; source: 'twelvedata' };

const DEFAULT_KEY = 'demo';
const MAX_BATCH_SIZE = 50;

const normalizeSymbol = (value: string) => value.trim().toUpperCase();

type TwelveDataBatch = Record<string, { price?: string | number } | { code?: number | string; message?: string }>;

const parsePrice = (value: unknown): number | null => {
  const num = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(num) && num > 0 ? num : null;
};

export const fetchTwelveDataQuotes = async (symbols: string[]): Promise<Record<string, ClientQuote>> => {
  const key = (process.env.NEXT_PUBLIC_TWELVEDATA_API_KEY || DEFAULT_KEY).trim();
  const unique = Array.from(new Set(symbols.map(normalizeSymbol).filter(Boolean)));
  if (!key || unique.length === 0) return {};

  const out: Record<string, ClientQuote> = {};
  const date = new Date().toISOString().slice(0, 10);

  for (let i = 0; i < unique.length; i += MAX_BATCH_SIZE) {
    const batch = unique.slice(i, i + MAX_BATCH_SIZE);
    try {
      const url = new URL('https://api.twelvedata.com/price');
      url.searchParams.set('symbol', batch.join(','));
      url.searchParams.set('apikey', key);
      const res = await fetch(url.toString());
      if (!res.ok) continue;
      const json = (await res.json()) as TwelveDataBatch & { price?: string | number; code?: number | string };
      if (json && typeof json === 'object' && 'code' in json && json.code) continue;

      if (json && typeof json === 'object' && 'price' in json) {
        const last = parsePrice(json.price);
        if (last && batch[0]) out[batch[0]] = { last, date, source: 'twelvedata' };
        continue;
      }

      for (const symbol of batch) {
        const entry = json?.[symbol] as { price?: string | number } | undefined;
        const last = parsePrice(entry?.price);
        if (!last) continue;
        out[symbol] = { last, date, source: 'twelvedata' };
      }
    } catch {
      // Ignore client quote errors; we only fill missing prices.
    }
  }

  return out;
};
