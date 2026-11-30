import { useEffect, useMemo, useState } from 'react';
import useSWR from 'swr';
import { LastPrice, loadPaperTradeAccount, PaperTradeAccount, savePaperTradeAccount, syncPaperTradePortfolio } from '../lib/paperTrade';

const fetcher = async <T,>(url: string): Promise<T> => {
  const res = await fetch(url);
  const contentType = res.headers.get('content-type') || '';

  let body: unknown;
  if (contentType.includes('application/json')) {
    try {
      body = await res.json();
    } catch {
      body = null;
    }
  } else {
    body = await res.text().catch(() => '');
  }

  if (!res.ok) {
    const apiError =
      body && typeof body === 'object' && 'error' in body && typeof (body as { error?: unknown }).error === 'string'
        ? (body as { error: string }).error
        : '';
    throw new Error(apiError || `Request failed (${res.status})`);
  }

  return body as T;
};

const moneyFormatter = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  maximumFractionDigits: 2,
});

const fmtMoney = (v: number) => moneyFormatter.format(v);

const fmtPct = (v: number) => `${(v * 100).toFixed(2)}%`;

export default function PaperTradePage() {
  const [account, setAccount] = useState<PaperTradeAccount | null>(null);
  const [isSyncingPending, setIsSyncingPending] = useState(false);

  useEffect(() => {
    let active = true;
    loadPaperTradeAccount().then((acct) => {
      if (active) setAccount(acct);
    });
    return () => {
      active = false;
    };
  }, []);

  const symbols = useMemo(() => Object.keys(account?.positions ?? {}), [account]);
  const quoteQuery = useMemo(() => {
    if (!symbols.length) return null;
    const params = new URLSearchParams({ symbols: symbols.join(',') });
    return `/api/quotes?${params.toString()}`;
  }, [symbols]);

  const lastPricesQuery = useMemo(() => {
    if (!symbols.length) return null;
    const params = new URLSearchParams({ symbols: symbols.join(',') });
    return `/api/lastPrices?${params.toString()}`;
  }, [symbols]);

  const { data: quoteResp } = useSWR<{ data: Record<string, { last: number; date?: string; time?: string }>; missing?: string[] }>(
    quoteQuery,
    fetcher,
    {
      refreshInterval: 15_000,
      dedupingInterval: 3_000,
      revalidateOnFocus: true,
    },
  );

  const { data: dbPriceResp } = useSWR<{ data: Record<string, LastPrice>; missing?: string[] }>(lastPricesQuery, fetcher, {
    refreshInterval: 60_000,
    dedupingInterval: 10_000,
    revalidateOnFocus: false,
  });

  const serverLastPrices: Record<string, LastPrice> = useMemo(() => {
    const out: Record<string, LastPrice> = { ...(dbPriceResp?.data ?? {}) };
    for (const [symbol, q] of Object.entries(quoteResp?.data ?? {})) {
      out[symbol] = { ...(out[symbol] ?? {}), lastClose: q.last, lastPriceDate: q.date };
    }
    return out;
  }, [dbPriceResp, quoteResp]);

  const lastPrices: Record<string, LastPrice> = useMemo(() => ({ ...serverLastPrices }), [serverLastPrices]);

  const missingPrices = useMemo(() => {
    const missing: string[] = [];
    for (const s of symbols) {
      const pos = account?.positions?.[s];
      const isActive =
        !!pos && Number.isFinite(pos.shares) && pos.shares > 0 && Number.isFinite(pos.avgPrice) && pos.avgPrice > 0;
      if (!isActive) continue;
      const last = lastPrices[s]?.lastClose;
      if (!(typeof last === 'number' && Number.isFinite(last) && last > 0)) missing.push(s);
    }
    return missing;
  }, [symbols, lastPrices, account]);

  const pendingSymbolsWithPrice = useMemo(() => {
    const pending: string[] = [];
    for (const symbol of symbols) {
      const pos = account?.positions?.[symbol];
      if (!pos) continue;
      const isPending =
        !Number.isFinite(pos.shares) || pos.shares <= 0 || !Number.isFinite(pos.avgPrice) || pos.avgPrice <= 0;
      if (!isPending) continue;
      const last = lastPrices[symbol]?.lastClose;
      if (typeof last === 'number' && Number.isFinite(last) && last > 0) pending.push(symbol);
    }
    return pending;
  }, [symbols, account, lastPrices]);

  useEffect(() => {
    if (!account || isSyncingPending) return;
    if (!pendingSymbolsWithPrice.length) return;
    if (!(account.cash > 0)) return;
    setIsSyncingPending(true);
    const ts = new Date().toISOString();
    const targetSymbols = Object.keys(account.positions);
    const result = syncPaperTradePortfolio(account, targetSymbols, lastPrices, ts);
    savePaperTradeAccount(result.account)
      .then(() => {
        setAccount(result.account);
      })
      .finally(() => {
        setIsSyncingPending(false);
      });
  }, [account, pendingSymbolsWithPrice, isSyncingPending, lastPrices]);

  const summary = useMemo(() => {
    const startingCash = account?.startingCash ?? 100_000;
    const cash = account?.cash ?? startingCash;
    let marketValue = 0;
    let costBasis = 0;
    for (const pos of Object.values(account?.positions ?? {})) {
      const last = lastPrices[pos.symbol]?.lastClose ?? 0;
      marketValue += pos.shares * (typeof last === 'number' ? last : 0);
      costBasis += pos.shares * pos.avgPrice;
    }
    const equity = cash + marketValue;
    const profit = equity - startingCash;
    const profitPct = startingCash > 0 ? profit / startingCash : 0;
    const unrealized = marketValue - costBasis;
    return { startingCash, cash, marketValue, equity, profit, profitPct, unrealized, costBasis };
  }, [account, lastPrices]);

  const resetAccount = async () => {
    const confirmed = typeof window === 'undefined' ? false : window.confirm('Reset paper account back to $100,000 and clear trades?');
    if (!confirmed) return;
    const next: PaperTradeAccount = {
      version: 1,
      startingCash: 100_000,
      cash: 100_000,
      positions: {},
      trades: [],
      updatedAt: new Date().toISOString(),
    };
    await savePaperTradeAccount(next);
    setAccount(next);
  };

  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 12 }}>
        <h1 style={{ margin: 0 }}>Virtual Paper Trade</h1>
        <button onClick={resetAccount} style={{ marginLeft: 'auto' }}>
          Reset account
        </button>
      </div>

      <div style={{ marginTop: 14, display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 12 }}>
        <SummaryCard label="Starting Cash" value={fmtMoney(summary.startingCash)} />
        <SummaryCard label="Cash" value={fmtMoney(summary.cash)} />
        <SummaryCard label="Market Value" value={fmtMoney(summary.marketValue)} />
        <SummaryCard
          label="Equity"
          value={`${fmtMoney(summary.equity)} (${summary.profit >= 0 ? '+' : ''}${fmtMoney(summary.profit)} / ${fmtPct(summary.profitPct)})`}
          valueColor={summary.profit >= 0 ? '#065f46' : '#b91c1c'}
        />
      </div>

      <div style={{ marginTop: 18 }}>
        <h2 style={{ margin: '0 0 10px' }}>Current Positions</h2>
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr>
                {['Symbol', 'Shares', 'Avg Price', 'Last', 'Market Value', 'Cost Basis', 'Unrealized P/L', 'Unrealized %'].map(
                  (h) => (
                    <th key={h} style={{ borderBottom: '1px solid #e5e7eb', textAlign: 'left', padding: '8px' }}>
                      {h}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {symbols.length ? (
                symbols
                  .slice()
                  .sort()
                  .map((symbol) => {
                    const pos = account?.positions?.[symbol];
                    if (!pos) return null;
                    const last = lastPrices[symbol]?.lastClose;
                    const hasLast = typeof last === 'number' && Number.isFinite(last) && last > 0;
                    const isPending =
                      !Number.isFinite(pos.shares) ||
                      pos.shares <= 0 ||
                      !Number.isFinite(pos.avgPrice) ||
                      pos.avgPrice <= 0;
                    const lastPrice = hasLast ? last : null;
                    const mv = hasLast ? pos.shares * (lastPrice as number) : null;
                    const cb = isPending ? null : pos.shares * pos.avgPrice;
                    const pl = hasLast && cb !== null ? mv! - cb : null;
                    const plPct = hasLast && cb && cb > 0 ? pl! / cb : null;
                    return (
                      <tr key={symbol}>
                        <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', fontWeight: 700 }}>{symbol}</td>
                        <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>
                          {isPending ? '—' : pos.shares.toFixed(6)}
                        </td>
                        <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>
                          {cb === null ? '—' : fmtMoney(pos.avgPrice)}
                        </td>
                        <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>
                          {hasLast ? fmtMoney(lastPrice as number) : isPending ? 'Pending' : '—'}
                        </td>
                        <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>
                          {mv === null ? '—' : fmtMoney(mv)}
                        </td>
                        <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>
                          {cb === null ? '—' : fmtMoney(cb)}
                        </td>
                        <td
                          style={{
                            padding: '6px 8px',
                            borderBottom: '1px solid #f3f4f6',
                            color: pl !== null && pl >= 0 ? '#065f46' : '#b91c1c',
                            fontWeight: pl === null ? 400 : 700,
                          }}
                        >
                          {pl === null ? '—' : `${pl >= 0 ? '+' : ''}${fmtMoney(pl)}`}
                        </td>
                        <td
                          style={{
                            padding: '6px 8px',
                            borderBottom: '1px solid #f3f4f6',
                            color: plPct !== null && plPct >= 0 ? '#065f46' : '#b91c1c',
                          }}
                        >
                          {plPct === null ? '—' : `${plPct >= 0 ? '+' : ''}${fmtPct(plPct)}`}
                        </td>
                      </tr>
                    );
                  })
              ) : (
                <tr>
                  <td colSpan={8} style={{ padding: 12, color: '#6b7280' }}>
                    No positions yet. Go to Stocks and select symbols, then click “Update paper trades”.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div style={{ marginTop: 22 }}>
        <h2 style={{ margin: '0 0 10px' }}>Trade History</h2>
        <div style={{ overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr>
                {['Time', 'Symbol', 'Side', 'Shares', 'Price', 'Amount'].map((h) => (
                  <th key={h} style={{ borderBottom: '1px solid #e5e7eb', textAlign: 'left', padding: '8px' }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(account?.trades ?? []).length ? (
                account!.trades
                  .slice()
                  .sort((a, b) => (a.ts < b.ts ? 1 : -1))
                  .map((t) => (
                    <tr key={t.id}>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', whiteSpace: 'nowrap' }}>
                        {new Date(t.ts).toLocaleString()}
                      </td>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', fontWeight: 700 }}>{t.symbol}</td>
                      <td
                        style={{
                          padding: '6px 8px',
                          borderBottom: '1px solid #f3f4f6',
                          fontWeight: 800,
                          color: t.side === 'BUY' ? '#1d4ed8' : '#b91c1c',
                        }}
                      >
                        {t.side}
                      </td>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>{t.shares.toFixed(6)}</td>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>{fmtMoney(t.price)}</td>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>
                        {t.side === 'BUY' ? '-' : '+'}
                        {fmtMoney(Math.abs(t.amount))}
                      </td>
                    </tr>
                  ))
              ) : (
                <tr>
                  <td colSpan={6} style={{ padding: 12, color: '#6b7280' }}>
                    No trades yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {missingPrices.length ? (
        <div style={{ marginTop: 16, color: '#b45309' }}>
          Missing latest prices for: {missingPrices.slice(0, 20).join(', ')}
          {missingPrices.length > 20 ? '…' : ''}
        </div>
      ) : null}
    </div>
  );
}

function SummaryCard({ label, value, valueColor }: { label: string; value: string; valueColor?: string }) {
  return (
    <div style={{ border: '1px solid #e5e7eb', borderRadius: 14, padding: 12, background: '#ffffff' }}>
      <div style={{ color: '#6b7280', fontSize: 12, fontWeight: 700 }}>{label}</div>
      <div style={{ marginTop: 6, color: valueColor ?? '#111827', fontSize: 18, fontWeight: 800 }}>{value}</div>
    </div>
  );
}
