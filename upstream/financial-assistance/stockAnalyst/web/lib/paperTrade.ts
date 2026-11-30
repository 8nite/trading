export type PaperTradeSide = 'BUY' | 'SELL';

export type PaperTrade = {
  id: string;
  ts: string;
  symbol: string;
  side: PaperTradeSide;
  shares: number;
  price: number;
  amount: number; // shares * price (positive for BUY, negative for SELL)
  reason: 'PORTFOLIO_SYNC';
};

export type PaperPosition = {
  symbol: string;
  shares: number;
  avgPrice: number;
  openedAt: string;
};

export type PaperTradeAccount = {
  version: 1;
  startingCash: number;
  cash: number;
  positions: Record<string, PaperPosition>;
  trades: PaperTrade[];
  updatedAt: string;
};

export type LastPrice = { lastClose?: number; lastPriceDate?: string };

export type PortfolioSyncResult = {
  account: PaperTradeAccount;
  warnings: string[];
};

const DEFAULT_STARTING_CASH = 100_000;

const safeUpper = (value: string) => value.trim().toUpperCase();

const nowIso = () => new Date().toISOString();

const randomId = () => {
  const c = globalThis.crypto as Crypto | undefined;
  if (c?.randomUUID) return c.randomUUID();
  return `pt_${Math.random().toString(16).slice(2)}_${Date.now()}`;
};

export const createDefaultAccount = (): PaperTradeAccount => ({
  version: 1,
  startingCash: DEFAULT_STARTING_CASH,
  cash: DEFAULT_STARTING_CASH,
  positions: {},
  trades: [],
  updatedAt: nowIso(),
});

const fetchJson = async <T,>(input: RequestInfo, init?: RequestInit): Promise<T> => {
  const res = await fetch(input, init);
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    throw new Error(text || `Request failed (${res.status})`);
  }
  return (await res.json()) as T;
};

export const loadPaperTradeAccount = async (): Promise<PaperTradeAccount> => {
  if (typeof window === 'undefined') return createDefaultAccount();
  try {
    const data = await fetchJson<{ data: PaperTradeAccount }>('\/api\/paperAccount');
    return data.data;
  } catch {
    return createDefaultAccount();
  }
};

export const savePaperTradeAccount = async (account: PaperTradeAccount) => {
  if (typeof window === 'undefined') return;
  await fetchJson<{ data: PaperTradeAccount }>('\/api\/paperAccount', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(account),
  });
};

const getPrice = (symbol: string, lastPrices: Record<string, LastPrice>): number | null => {
  const p = lastPrices[symbol]?.lastClose;
  return typeof p === 'number' && Number.isFinite(p) && p > 0 ? p : null;
};

const isActivePosition = (pos?: PaperPosition) =>
  !!pos && Number.isFinite(pos.shares) && pos.shares > 0 && Number.isFinite(pos.avgPrice) && pos.avgPrice > 0;

export const syncPaperTradePortfolio = (
  account: PaperTradeAccount,
  targetSymbolsInput: Iterable<string>,
  lastPrices: Record<string, LastPrice>,
  ts: string = nowIso(),
): PortfolioSyncResult => {
  const warnings: string[] = [];
  const targetSymbols = new Set(Array.from(targetSymbolsInput, (s) => safeUpper(s)).filter(Boolean));

  const positions: Record<string, PaperPosition> = { ...account.positions };
  const currentSymbols = new Set(Object.keys(positions));
  const trades: PaperTrade[] = [...account.trades];
  let cash = account.cash;

  const toRemove = Array.from(currentSymbols).filter((s) => !targetSymbols.has(s));
  const toAddAll = Array.from(targetSymbols).filter((s) => !isActivePosition(positions[s]));

  // 1) Sells (symbols removed from portfolio)
  for (const symbol of toRemove) {
    const pos = positions[symbol];
    if (!pos) continue;
    if (!isActivePosition(pos)) {
      delete positions[symbol];
      continue;
    }

    const price = getPrice(symbol, lastPrices);
    if (!price) {
      warnings.push(`Missing latest price for ${symbol}; kept position (cannot sell).`);
      continue;
    }

    const proceeds = pos.shares * price;
    cash += proceeds;
    trades.push({
      id: randomId(),
      ts,
      symbol,
      side: 'SELL',
      shares: pos.shares,
      price,
      amount: -proceeds,
      reason: 'PORTFOLIO_SYNC',
    });
    delete positions[symbol];
  }

  // 2) Buys (new symbols)
  const toAdd = toAddAll.filter((symbol) => {
    const price = getPrice(symbol, lastPrices);
    if (!price) {
      if (!positions[symbol]) {
        positions[symbol] = { symbol, shares: 0, avgPrice: 0, openedAt: ts };
      }
      warnings.push(`Missing latest price for ${symbol}; added as pending position.`);
      return false;
    }
    return true;
  });

  if (toAdd.length > 0) {
    const allocationPerSymbol = cash / toAdd.length;
    if (!(allocationPerSymbol > 0)) {
      warnings.push('No available cash to buy new positions; kept pending positions.');
    } else {
    for (const symbol of toAdd) {
      const price = getPrice(symbol, lastPrices);
      if (!price) continue;

      const shares = allocationPerSymbol / price; // allow fractional shares
      const cost = shares * price;
      if (!(shares > 0) || !(cost > 0)) {
        warnings.push(`No available cash to buy ${symbol}; kept pending position.`);
        continue;
      }
      cash -= cost;

      positions[symbol] = { symbol, shares, avgPrice: price, openedAt: ts };
      trades.push({
        id: randomId(),
        ts,
        symbol,
        side: 'BUY',
        shares,
        price,
        amount: cost,
        reason: 'PORTFOLIO_SYNC',
      });
    }
    }
  }

  const next: PaperTradeAccount = {
    ...account,
    cash,
    positions,
    trades,
    updatedAt: ts,
  };

  return { account: next, warnings };
};
