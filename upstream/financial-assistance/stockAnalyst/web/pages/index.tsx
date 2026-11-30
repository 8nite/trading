import Link from 'next/link';
import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import useSWR from 'swr';
import { loadPaperTradeAccount, savePaperTradeAccount, syncPaperTradePortfolio } from '../lib/paperTrade';
import { TechnicalIndicators, SignalBadge } from '../components/TechnicalIndicators';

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

function TradingViewWidget({ symbol, height }: { symbol: string; height: number }) {
  const containerId = `tv-${symbol.replace(/[^A-Z0-9.-]/g, '-')}`;

  useEffect(() => {
    const container = document.getElementById(containerId);
    if (!container) return;

    container.innerHTML = '';
    const script = document.createElement('script');
    script.src = 'https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js';
    script.type = 'text/javascript';
    script.async = true;
    script.textContent = JSON.stringify({
      autosize: true,
      symbol,
      interval: 'D',
      range: '12m',
      timezone: 'Etc/UTC',
      theme: 'light',
      style: '1',
      locale: 'en',
      allow_symbol_change: false,
      calendar: false,
      hide_side_toolbar: true,
      hide_top_toolbar: true,
      hide_legend: true,
      support_host: 'https://www.tradingview.com',
    });
    container.appendChild(script);

    return () => {
      container.innerHTML = '';
    };
  }, [containerId, symbol]);

  return (
    <div style={{ height }}>
      <div id={containerId} style={{ height: '100%', width: '100%' }} />
    </div>
  );
}

const pageSizes = [10, 20, 50, 100];
const columns = [
  { key: 'symbol', label: 'Symbol' },
  { key: 'sector', label: 'Sector' },
  { key: 'technicalSignal', label: 'Signal' },
  { key: 'score', label: 'Score' },
  { key: 'suddenDeath', label: 'SD' },
  { key: 'pe', label: 'PE' },
  { key: 'beta', label: 'Beta' },
  { key: 'peg', label: 'PEG' },
  { key: 'roe', label: 'ROE' },
  { key: 'eps', label: 'EPS' },
  { key: 'grossMargin', label: 'Gross Margin' },
  { key: 'operatingExpenses', label: 'OpEx' },
  { key: 'cfo', label: 'CFO' },
  { key: 'cfi', label: 'CFI' },
  { key: 'cff', label: 'CFF' },
  { key: 'currentAssets', label: 'Current Assets' },
  { key: 'currentLiabilities', label: 'Current Liab' },
  { key: 'noncurrentLiabilities', label: 'Noncurrent Liab' },
  { key: 'totalAssets', label: 'Total Assets' },
  { key: 'totalStockholdersEquity', label: 'Equity' },
  { key: 'lastClose', label: 'Last Close' },
  { key: 'lastPriceDate', label: 'Last Price Date' },
  { key: 'fetchedAt', label: 'Fundamentals Fetched' },
] as const;

type Row = {
  symbol: string;
  name?: string;
  technicalSignal?: 'bullish' | 'bearish' | 'neutral';
  score?: number;
  suddenDeath?: boolean;
  pe?: number;
  beta?: number;
  peg?: number;
  sector?: string;
  industry?: string;
  roe?: number;
  eps?: number;
  grossMargin?: number;
  operatingExpenses?: number;
  cfo?: number;
  cfi?: number;
  cff?: number;
  currentAssets?: number;
  currentLiabilities?: number;
  noncurrentLiabilities?: number;
  totalAssets?: number;
  totalStockholdersEquity?: number;
  lastClose?: number;
  lastPriceDate?: string;
  fetchedAt?: string;
};

type SortKey = typeof columns[number]['key'];
const sortableKeys = new Set<SortKey>(['symbol', 'sector', 'score', 'suddenDeath', 'pe', 'beta', 'peg', 'fetchedAt', 'technicalSignal']);

type ApiResponse = {
  page: number;
  pageSize: number;
  total: number;
  data: Row[];
};

export default function Home() {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [search, setSearch] = useState('');
  const [requireFundamentals, setRequireFundamentals] = useState(true);
  const [sort, setSort] = useState<SortKey>('score');
  const [direction, setDirection] = useState<'asc' | 'desc'>('desc');
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [paperSymbols, setPaperSymbols] = useState<Record<string, boolean>>({});
  const [paperStatus, setPaperStatus] = useState<{ message?: string; warnings?: string[] } | null>(null);
  const [isApplyingPaper, setIsApplyingPaper] = useState(false);
  const tableContainerRef = useRef<HTMLDivElement>(null);
  const [containerWidth, setContainerWidth] = useState(0);

  useEffect(() => {
    if (!tableContainerRef.current) return;
    const updateWidth = () => {
      if (tableContainerRef.current) {
        setContainerWidth(tableContainerRef.current.clientWidth);
      }
    };
    updateWidth();
    const observer = new ResizeObserver(updateWidth);
    observer.observe(tableContainerRef.current);
    return () => observer.disconnect();
  }, []);

  const query = useMemo(() => {
    const params = new URLSearchParams({
      page: String(page),
      pageSize: String(pageSize),
      sort,
      direction,
    });
    if (requireFundamentals) params.set('requireFundamentals', '1');
    if (search.trim()) params.set('search', search.trim());
    return `/api/metrics?${params.toString()}`;
  }, [page, pageSize, sort, direction, search, requireFundamentals]);

  const { data, error, isValidating } = useSWR<ApiResponse>(query, fetcher, {
    revalidateOnFocus: true,
    refreshInterval: 5000, // Refresh every 5 seconds for real-time updates
    dedupingInterval: 2000,
  });

  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.pageSize)) : 1;

  const toggleSort = (key: SortKey) => {
    if (!sortableKeys.has(key)) return;
    if (sort === key) {
      setDirection((d) => (d === 'asc' ? 'desc' : 'asc'));
    } else {
      setSort(key);
      setDirection('asc');
    }
  };

  useEffect(() => {
    setPage(1);
  }, [search, pageSize, requireFundamentals]);

  useEffect(() => {
    setExpanded({});
  }, [page, pageSize, search, sort, direction]);

  useEffect(() => {
    let active = true;
    loadPaperTradeAccount().then((acct) => {
      if (!active) return;
      const symbols: Record<string, boolean> = {};
      for (const s of Object.keys(acct.positions)) symbols[s] = true;
      setPaperSymbols(symbols);
    });
    return () => {
      active = false;
    };
  }, []);

  const toggleExpanded = (symbol: string) => {
    setExpanded((prev) => ({ ...prev, [symbol]: !prev[symbol] }));
  };

  const togglePaperSymbol = (symbol: string, checked: boolean) => {
    setPaperSymbols((prev) => {
      const next = { ...prev };
      if (checked) next[symbol] = true;
      else delete next[symbol];
      return next;
    });
  };

  const applyPaperPortfolio = async () => {
    setPaperStatus(null);
    setIsApplyingPaper(true);
    try {
      const acct = await loadPaperTradeAccount();
      const target = Object.keys(paperSymbols);
      const current = Object.keys(acct.positions);
      const currentSet = new Set(current);
      const targetSet = new Set(target);
      const toRemove = current.filter((s) => !targetSet.has(s));
      const toAdd = target.filter((s) => !currentSet.has(s));
      const pending = target.filter((s) => {
        const pos = acct.positions[s];
        return !!pos && (!Number.isFinite(pos.shares) || pos.shares <= 0 || !Number.isFinite(pos.avgPrice) || pos.avgPrice <= 0);
      });
      const tradeSymbols = Array.from(new Set([...toRemove, ...toAdd, ...pending]));

      const gridPrices: Record<string, { lastClose?: number; lastPriceDate?: string }> = {};
      for (const row of data?.data ?? []) {
        if (row.symbol && typeof row.lastClose === 'number') {
          gridPrices[row.symbol] = { lastClose: row.lastClose, lastPriceDate: row.lastPriceDate };
        }
      }

      const lastFromDb =
        tradeSymbols.length > 0
          ? await fetcher<{ data: Record<string, { lastClose?: number; lastPriceDate?: string }>; missing: string[] }>(
              `/api/lastPrices?${new URLSearchParams({ symbols: tradeSymbols.join(',') }).toString()}`,
            )
          : { data: {}, missing: [] as string[] };

      // For symbols being added/removed, prefer a fresh backend quote (free source) over stored DB last close.
      const quotes =
        tradeSymbols.length > 0
          ? await fetcher<{ data: Record<string, { last: number; date?: string; time?: string }>; missing: string[] }>(
              `/api/quotes?${new URLSearchParams({ symbols: tradeSymbols.join(',') }).toString()}`,
            )
          : { data: {}, missing: [] as string[] };

      const mergedPrices: Record<string, { lastClose?: number; lastPriceDate?: string }> = {
        ...gridPrices,
        ...lastFromDb.data,
      };
      for (const [symbol, q] of Object.entries(quotes.data)) {
        mergedPrices[symbol] = {
          ...(mergedPrices[symbol] ?? {}),
          lastClose: q.last,
          lastPriceDate: q.date,
        };
      }

      const result = syncPaperTradePortfolio(acct, target, mergedPrices);
      await savePaperTradeAccount(result.account);
      const missingAfterMerge = tradeSymbols.filter((s) => {
        const last = mergedPrices[s]?.lastClose;
        return !(typeof last === 'number' && Number.isFinite(last) && last > 0);
      });
      setPaperStatus({
        message: `Paper portfolio updated. Positions: ${Object.keys(result.account.positions).length}`,
        warnings: result.warnings.length
          ? result.warnings
          : missingAfterMerge.length
            ? missingAfterMerge.map((s) => `Missing latest price for ${s}.`)
            : [],
      });
    } catch (e) {
      setPaperStatus({ message: e instanceof Error ? e.message : 'Failed to update paper portfolio' });
    } finally {
      setIsApplyingPaper(false);
    }
  };

  return (
    <div>
      <h1>Stock Metrics</h1>

      <div
        style={{
          display: 'flex',
          gap: 10,
          alignItems: 'center',
          margin: '10px 0 16px',
          padding: '10px 12px',
          border: '1px solid #e5e7eb',
          borderRadius: 12,
          background: '#f9fafb',
        }}
      >
        <div style={{ fontWeight: 700, color: '#111827' }}>Paper Trade</div>
        <div style={{ color: '#6b7280' }}>{Object.keys(paperSymbols).length} symbols in portfolio</div>
        <button onClick={applyPaperPortfolio} disabled={isApplyingPaper} style={{ marginLeft: 'auto' }}>
          {isApplyingPaper ? 'Updating…' : 'Update paper trades'}
        </button>
        <Link href="/paper" style={{ color: '#1f2937', fontWeight: 600, textDecoration: 'none' }}>
          View dashboard →
        </Link>
      </div>
      {paperStatus?.message ? (
        <div style={{ marginBottom: 12, color: '#111827' }}>
          <div style={{ fontWeight: 600 }}>{paperStatus.message}</div>
          {paperStatus.warnings?.length ? (
            <div style={{ marginTop: 6, color: '#b45309' }}>
              {paperStatus.warnings.slice(0, 5).map((w) => (
                <div key={w}>{w}</div>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      <div style={{ display: 'flex', gap: '12px', alignItems: 'center', margin: '12px 0' }}>
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value.toUpperCase())}
          placeholder="Search symbol"
          style={{ padding: '8px', minWidth: '220px' }}
        />
        <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <input
            type="checkbox"
            checked={requireFundamentals}
            onChange={(e) => setRequireFundamentals(e.target.checked)}
          />
          Hide missing fundamentals (PE/Beta/PEG)
        </label>
        <label>
          Page size:
          <select value={pageSize} onChange={(e) => setPageSize(Number(e.target.value))} style={{ marginLeft: '6px' }}>
            {pageSizes.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <span style={{ marginLeft: 'auto' }}>
          {isValidating ? 'Loading…' : error ? 'Error loading data' : ''}
        </span>
      </div>

      <div style={{ overflowX: 'auto' }} ref={tableContainerRef}>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead>
            <tr>
              <th style={{ borderBottom: '1px solid #ccc', textAlign: 'left', padding: '8px', width: 44 }}>PT</th>
              {columns.map((col) => (
                <th
                  key={col.key}
                  onClick={() => toggleSort(col.key)}
                  style={{
                    cursor: sortableKeys.has(col.key) ? 'pointer' : 'default',
                    borderBottom: '1px solid #ccc',
                    textAlign: 'left',
                    padding: '8px',
                  }}
                >
                  {col.label} {sortableKeys.has(col.key) && sort === col.key ? (direction === 'asc' ? '▲' : '▼') : ''}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data?.data.map((row) => {
              const isExpanded = Boolean(expanded[row.symbol]);
              return (
                <Fragment key={row.symbol}>
                  <tr key={row.symbol}>
                    <td style={{ padding: '6px 8px', borderBottom: '1px solid #eee' }}>
                      <input
                        type="checkbox"
                        checked={Boolean(paperSymbols[row.symbol])}
                        onChange={(e) => togglePaperSymbol(row.symbol, e.target.checked)}
                        aria-label={`Toggle ${row.symbol} in paper portfolio`}
                      />
                    </td>
                    {columns.map((col) => {
                      if (col.key === 'symbol') {
                        return (
                          <td
                            key={col.key}
                            style={{ padding: '6px 8px', borderBottom: '1px solid #eee', whiteSpace: 'nowrap' }}
                          >
                            <button
                              onClick={() => toggleExpanded(row.symbol)}
                              style={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: 8,
                                border: 'none',
                                background: 'transparent',
                                padding: 0,
                                cursor: 'pointer',
                                color: '#111827',
                                fontWeight: 600,
                              }}
                              aria-expanded={isExpanded}
                              aria-controls={`candles-${row.symbol}`}
                              title="Toggle 5Y daily chart"
                            >
                              <span style={{ width: 14, display: 'inline-block' }}>{isExpanded ? '▼' : '▶'}</span>
                              <span>{row.symbol}</span>
                            </button>
                          </td>
                        );
                      }
                      if (col.key === 'suddenDeath') {
                        const isSuddenDeath = Boolean(row.suddenDeath);
                        return (
                          <td
                            key={col.key}
                            style={{
                              padding: '6px 8px',
                              borderBottom: '1px solid #eee',
                              whiteSpace: 'nowrap',
                              color: isSuddenDeath ? '#b91c1c' : '#6b7280',
                              fontWeight: isSuddenDeath ? 700 : 400,
                            }}
                            title={isSuddenDeath ? 'Sudden-death flag triggered' : 'No sudden-death signal'}
                          >
                            {isSuddenDeath ? 'YES' : '—'}
                          </td>
                        );
                      }
                      if (col.key === 'technicalSignal') {
                        return (
                          <td key={col.key} style={{ padding: '6px 8px', borderBottom: '1px solid #eee' }}>
                             {row.technicalSignal ? <SignalBadge signal={row.technicalSignal} /> : '—'}
                          </td>
                        );
                      }
                      return (
                        <td key={col.key} style={{ padding: '6px 8px', borderBottom: '1px solid #eee', whiteSpace: 'nowrap' }}>
                          {row[col.key as keyof Row] ?? '—'}
                        </td>
                      );
                    })}
                  </tr>
                  {isExpanded ? (
                      <CandlesRow
                        symbol={row.symbol}
                        name={row.name}
                        sector={row.sector}
                        industry={row.industry}
                        colSpan={columns.length + 1}
                        width={containerWidth}
                      />
                  ) : null}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>

      <div style={{ display: 'flex', gap: '12px', alignItems: 'center', marginTop: '12px' }}>
        <button disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
          Prev
        </button>
        <span>
          Page {page} of {totalPages}
        </span>
        <button disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>
          Next
        </button>
        <span style={{ marginLeft: 'auto' }}>Total: {data?.total ?? 0}</span>
      </div>
    </div>
  );
}

function CandlesRow({
  symbol,
  name,
  sector,
  industry,
  colSpan,
  width,
}: {
  symbol: string;
  name?: string;
  sector?: string;
  industry?: string;
  colSpan: number;
  width?: number;
}) {
  const shouldFetchProfile = !(name && sector && industry);
  const { data: profile } = useSWR<{ name?: string; sector?: string; industry?: string }>(
    shouldFetchProfile ? `/api/profile?symbol=${symbol}` : null,
    fetcher,
    {
      revalidateOnFocus: false,
      dedupingInterval: 60_000,
    },
  );

  const displayName = profile?.name ?? name;
  const displaySector = profile?.sector ?? sector;
  const displayIndustry = profile?.industry ?? industry;
  const industryText = [
    displaySector ? `Sector: ${displaySector}` : null,
    displayIndustry ? `Industry: ${displayIndustry}` : null,
  ]
    .filter(Boolean)
    .join(' • ');
  return (
    <tr>
      <td
        colSpan={colSpan}
        id={`candles-${symbol}`}
        style={{ padding: 0, borderBottom: '1px solid #eee', background: '#fafafa' }}
      >
        <div
          style={{
            position: 'sticky',
            left: 0,
            width: width ? width : 'min(100%, calc(100vw - 48px))',
            boxSizing: 'border-box',
            paddingLeft: 0,
            paddingRight: 0,
            paddingTop: 10,
            paddingBottom: 16,
          }}
        >
          <div style={{ display: 'flex', gap: 12, alignItems: 'baseline', marginBottom: 8 }}>
            <div style={{ fontWeight: 600 }}>
              {symbol}
              {displayName ? <span style={{ fontWeight: 400, color: '#6b7280' }}>{` — ${displayName}`}</span> : null} chart
              (TradingView)
            </div>
            <a
              href="https://www.tradingview.com/"
              target="_blank"
              rel="noreferrer"
              style={{ marginLeft: 'auto', color: '#6b7280', fontSize: 12, textDecoration: 'none' }}
            >
              tradingview.com
            </a>
          </div>
          {industryText ? <div style={{ color: '#6b7280', fontSize: 12, marginBottom: 8 }}>{industryText}</div> : null}
          <TradingViewWidget symbol={symbol} height={240} />
          <div style={{ color: '#6b7280', fontSize: 12, marginTop: 6 }}>
            If the chart doesn’t load, try disabling ad/script blockers for this page.
          </div>
          <TechnicalIndicators symbol={symbol} />
        </div>
      </td>
    </tr>
  );
}
