import { useEffect, useState } from 'react';
import useSWR from 'swr';

type PatternResult = {
  pattern: string;
  detected: boolean;
  signal?: 'bullish' | 'bearish' | 'neutral';
};

type IndicatorResult = {
  name: string;
  value: number | null;
  signal?: 'bullish' | 'bearish' | 'neutral';
};

type TechnicalAnalysisResult = {
  symbol: string;
  analyzedAt: string;
  dataPoints: number;
  patterns: PatternResult[];
  indicators: IndicatorResult[];
  overallSignal: 'bullish' | 'bearish' | 'neutral';
};

type TechnicalsResponse = {
  data: TechnicalAnalysisResult | null;
  error?: string;
};

const fetcher = async <T,>(url: string): Promise<T> => {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`Request failed (${res.status})`);
  return res.json();
};

const signalColor = (signal?: 'bullish' | 'bearish' | 'neutral') => {
  if (signal === 'bullish') return '#16a34a';
  if (signal === 'bearish') return '#dc2626';
  return '#6b7280';
};

const signalBg = (signal?: 'bullish' | 'bearish' | 'neutral') => {
  if (signal === 'bullish') return '#dcfce7';
  if (signal === 'bearish') return '#fee2e2';
  return '#f3f4f6';
};

export const SignalBadge = ({ signal }: { signal?: 'bullish' | 'bearish' | 'neutral' }) => (
  <span
    style={{
      display: 'inline-block',
      padding: '4px 10px',
      borderRadius: 12,
      fontSize: 12,
      fontWeight: 600,
      textTransform: 'uppercase',
      color: signalColor(signal),
      background: signalBg(signal),
    }}
  >
    {signal ?? '—'}
  </span>
);

export function TechnicalIndicators({ symbol }: { symbol: string }) {
  const { data, error, isLoading } = useSWR<TechnicalsResponse>(
    `/api/technicals?symbol=${symbol}`,
    fetcher,
    {
      revalidateOnFocus: false,
      dedupingInterval: 60_000,
    }
  );

  if (isLoading) {
    return (
      <div style={{ padding: '12px 0', color: '#6b7280', fontSize: 13 }}>
        Loading technical analysis...
      </div>
    );
  }

  if (error) {
    return (
      <div style={{ padding: '12px 0', color: '#dc2626', fontSize: 13 }}>
        Failed to load technical analysis
      </div>
    );
  }

  if (!data?.data) {
    return (
      <div style={{ padding: '12px 0', color: '#6b7280', fontSize: 13 }}>
        {data?.error || 'No technical analysis available (insufficient data)'}
      </div>
    );
  }

  const { patterns, indicators, overallSignal, dataPoints } = data.data;

  return (
    <div
      style={{
        padding: '16px',
        background: '#fff',
        borderRadius: 8,
        border: '1px solid #e5e7eb',
        marginTop: 12,
      }}
    >
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
        <h4 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>Technical Analysis</h4>
        <SignalBadge signal={overallSignal} />
        <span style={{ fontSize: 12, color: '#6b7280', marginLeft: 'auto' }}>
          {dataPoints} data points
        </span>
      </div>

      {/* Indicators */}
      <div style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12, fontWeight: 600, color: '#374151', marginBottom: 8 }}>
          Indicators
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {indicators.length === 0 ? (
            <span style={{ fontSize: 13, color: '#6b7280' }}>None</span>
          ) : (
            indicators.map((ind) => (
              <div
                key={ind.name}
                style={{
                  padding: '8px 12px',
                  background: signalBg(ind.signal),
                  borderRadius: 6,
                  fontSize: 13,
                }}
              >
                <span style={{ fontWeight: 500 }}>{ind.name}:</span>{' '}
                <span style={{ color: signalColor(ind.signal), fontWeight: 600 }}>
                  {ind.value !== null ? ind.value : '—'}
                </span>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Patterns */}
      <div>
        <div style={{ fontSize: 12, fontWeight: 600, color: '#374151', marginBottom: 8 }}>
          Candlestick Patterns
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {patterns.length === 0 ? (
            <span style={{ fontSize: 13, color: '#6b7280' }}>No patterns detected</span>
          ) : (
            patterns.map((p) => (
              <div
                key={p.pattern}
                style={{
                  padding: '6px 10px',
                  background: signalBg(p.signal),
                  borderRadius: 6,
                  fontSize: 13,
                  fontWeight: 500,
                  color: signalColor(p.signal),
                }}
              >
                {p.pattern}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
