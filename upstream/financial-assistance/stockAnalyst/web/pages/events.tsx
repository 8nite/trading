import Link from 'next/link';
import { useMemo, useState } from 'react';
import {
  loadPaperTradeAccount,
  savePaperTradeAccount,
  syncPaperTradePortfolio,
  type LastPrice,
} from '../lib/paperTrade';
import type { EventIdea, EventLabResponse } from '../lib/eventLab';

const exampleNarratives = [
  'Fed stays higher for longer and yields keep grinding up while inflation remains sticky.',
  'AI data-center capex accelerates again as hyperscalers step up GPU and server spending.',
  'Oil spikes after supply disruptions and OPEC extends output cuts.',
  'Tariffs escalate on electronics imports and export controls widen.',
];

const fetchJson = async <T,>(input: RequestInfo, init?: RequestInit): Promise<T> => {
  const res = await fetch(input, init);
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const message =
      body && typeof body === 'object' && 'error' in body && typeof (body as { error?: unknown }).error === 'string'
        ? (body as { error: string }).error
        : `Request failed (${res.status})`;
    throw new Error(message);
  }
  return body as T;
};

const pct = (value: number) => `${(value * 100).toFixed(0)}%`;

const numberFmt = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
const currencyFmt = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });

const signalColor: Record<string, string> = {
  bullish: '#166534',
  bearish: '#991b1b',
  neutral: '#374151',
};

const directionStyles: Record<EventIdea['direction'], { bg: string; color: string; label: string }> = {
  long: { bg: '#dcfce7', color: '#166534', label: 'Long' },
  short: { bg: '#fee2e2', color: '#991b1b', label: 'Hedge / Avoid' },
  watch: { bg: '#e0f2fe', color: '#0f766e', label: 'Watch' },
};

function ProbabilityBar({ bull, base, bear }: { bull: number; base: number; bear: number }) {
  return (
    <div style={{ display: 'grid', gap: 6 }}>
      <div style={{ display: 'flex', fontSize: 12, color: '#475569', justifyContent: 'space-between' }}>
        <span>Bull {pct(bull)}</span>
        <span>Base {pct(base)}</span>
        <span>Bear {pct(bear)}</span>
      </div>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: `${bull * 100}% ${base * 100}% ${bear * 100}%`,
          height: 10,
          borderRadius: 999,
          overflow: 'hidden',
          background: '#e5e7eb',
        }}
      >
        <div style={{ background: '#22c55e' }} />
        <div style={{ background: '#94a3b8' }} />
        <div style={{ background: '#ef4444' }} />
      </div>
    </div>
  );
}

function IdeaCard({ idea }: { idea: EventIdea }) {
  const direction = directionStyles[idea.direction];
  return (
    <article
      style={{
        border: '1px solid #e5e7eb',
        borderRadius: 16,
        padding: 18,
        background: '#fff',
        boxShadow: '0 10px 24px rgba(15, 23, 42, 0.04)',
        display: 'grid',
        gap: 14,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'flex-start' }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h3 style={{ margin: 0, fontSize: 24, letterSpacing: '-0.03em' }}>{idea.symbol}</h3>
            <span
              style={{
                padding: '4px 9px',
                borderRadius: 999,
                background: direction.bg,
                color: direction.color,
                fontSize: 12,
                fontWeight: 700,
              }}
            >
              {direction.label}
            </span>
            <span
              style={{
                padding: '4px 9px',
                borderRadius: 999,
                background: '#f8fafc',
                color: signalColor[idea.technicalSignal],
                border: `1px solid ${signalColor[idea.technicalSignal]}22`,
                fontSize: 12,
                fontWeight: 700,
              }}
            >
              {idea.technicalSignal}
            </span>
          </div>
          <div style={{ marginTop: 6, color: '#475569' }}>
            {idea.name ? `${idea.name} | ` : ''}
            {idea.sector || 'Unknown sector'}
            {idea.industry ? ` | ${idea.industry}` : ''}
          </div>
        </div>
        <div style={{ textAlign: 'right' }}>
          <div style={{ color: '#0f172a', fontWeight: 800, fontSize: 20 }}>{Math.round(idea.scenarioFit * 100)}</div>
          <div style={{ color: '#64748b', fontSize: 12 }}>scenario fit</div>
        </div>
      </div>

      <ProbabilityBar bull={idea.bullProbability} base={idea.baseProbability} bear={idea.bearProbability} />

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 10 }}>
        <Metric label="Analysis" value={typeof idea.analysisScore === 'number' ? numberFmt.format(idea.analysisScore) : '—'} />
        <Metric label="Last Close" value={typeof idea.lastClose === 'number' ? currencyFmt.format(idea.lastClose) : '—'} />
        <Metric label="PE" value={typeof idea.pe === 'number' ? numberFmt.format(idea.pe) : '—'} />
        <Metric label="Beta" value={typeof idea.beta === 'number' ? numberFmt.format(idea.beta) : '—'} />
      </div>

      <div style={{ display: 'grid', gap: 8 }}>
        <SectionTitle>Why it fits</SectionTitle>
        {idea.reasons.length ? (
          <ul style={{ margin: 0, paddingLeft: 18, color: '#0f172a' }}>
            {idea.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        ) : (
          <div style={{ color: '#64748b' }}>No strong positive fit detected.</div>
        )}
      </div>

      <div style={{ display: 'grid', gap: 8 }}>
        <SectionTitle>Risks</SectionTitle>
        {idea.risks.length ? (
          <ul style={{ margin: 0, paddingLeft: 18, color: '#475569' }}>
            {idea.risks.map((risk) => (
              <li key={risk}>{risk}</li>
            ))}
          </ul>
        ) : (
          <div style={{ color: '#64748b' }}>No major extra flags from the heuristic.</div>
        )}
      </div>
    </article>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ padding: 12, borderRadius: 12, background: '#f8fafc' }}>
      <div style={{ color: '#64748b', fontSize: 12 }}>{label}</div>
      <div style={{ marginTop: 4, color: '#0f172a', fontWeight: 700 }}>{value}</div>
    </div>
  );
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return <div style={{ color: '#0f172a', fontSize: 13, fontWeight: 800, textTransform: 'uppercase', letterSpacing: '0.06em' }}>{children}</div>;
}

export default function EventLabPage() {
  const [narrative, setNarrative] = useState(exampleNarratives[0]!);
  const [focusTickers, setFocusTickers] = useState('NVDA, AMD, JPM, XOM, COST');
  const [result, setResult] = useState<EventLabResponse | null>(null);
  const [error, setError] = useState('');
  const [isRunning, setIsRunning] = useState(false);
  const [isPaperSyncing, setIsPaperSyncing] = useState(false);
  const [paperStatus, setPaperStatus] = useState<{ message: string; warnings?: string[] } | null>(null);

  const topLongSymbols = useMemo(() => result?.topLongs.slice(0, 5).map((idea) => idea.symbol) ?? [], [result]);

  const runScenario = async () => {
    setIsRunning(true);
    setError('');
    setPaperStatus(null);
    try {
      const payload = await fetchJson<EventLabResponse>('/api/eventLab', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          narrative,
          focusTickers,
          maxIdeas: 6,
        }),
      });
      setResult(payload);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scenario run failed.');
    } finally {
      setIsRunning(false);
    }
  };

  const syncTopLongsToPaper = async () => {
    if (topLongSymbols.length === 0) return;
    setIsPaperSyncing(true);
    setPaperStatus(null);
    try {
      const params = new URLSearchParams({ symbols: topLongSymbols.join(',') });
      const lastPricesResp = await fetchJson<{ data: Record<string, LastPrice>; missing?: string[] }>(`/api/lastPrices?${params.toString()}`);
      const account = await loadPaperTradeAccount();
      const existingSymbols = Object.keys(account.positions);
      const targetSymbols = Array.from(new Set([...existingSymbols, ...topLongSymbols]));
      const sync = syncPaperTradePortfolio(account, targetSymbols, lastPricesResp.data, new Date().toISOString());
      await savePaperTradeAccount(sync.account);
      setPaperStatus({
        message: `Added ${topLongSymbols.join(', ')} to the virtual paper portfolio.`,
        warnings: sync.warnings,
      });
    } catch (err) {
      setPaperStatus({
        message: err instanceof Error ? err.message : 'Paper sync failed.',
      });
    } finally {
      setIsPaperSyncing(false);
    }
  };

  return (
    <div style={{ display: 'grid', gap: 20 }}>
      <section
        style={{
          padding: 24,
          borderRadius: 24,
          background: 'linear-gradient(135deg, #ecfeff 0%, #eff6ff 52%, #f8fafc 100%)',
          border: '1px solid #dbeafe',
          display: 'grid',
          gap: 16,
        }}
      >
        <div style={{ maxWidth: 920 }}>
          <div style={{ color: '#0f766e', fontSize: 13, fontWeight: 800, letterSpacing: '0.08em', textTransform: 'uppercase' }}>
            Event Lab
          </div>
          <h1 style={{ margin: '8px 0 10px', fontSize: 38, letterSpacing: '-0.04em', lineHeight: 1.05 }}>Scenario-driven stock ideas from your existing trading stack</h1>
          <p style={{ margin: 0, color: '#334155', fontSize: 16, maxWidth: 760 }}>
            This is the MiroFish-style layer adapted to your app. You describe the event narrative, the lab matches it against the local stock universe, and it ranks long candidates, hedges, and watchlist names using sector fit, technicals, and your existing analysis score.
          </p>
        </div>

        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {exampleNarratives.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => setNarrative(example)}
              style={{
                border: '1px solid #bae6fd',
                background: '#fff',
                borderRadius: 999,
                padding: '10px 14px',
                color: '#0f172a',
                cursor: 'pointer',
              }}
            >
              {example}
            </button>
          ))}
        </div>
      </section>

      <section style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: 20, padding: 20, display: 'grid', gap: 14 }}>
        <label style={{ display: 'grid', gap: 8 }}>
          <span style={{ fontWeight: 700, color: '#0f172a' }}>Event narrative</span>
          <textarea
            value={narrative}
            onChange={(event) => setNarrative(event.target.value)}
            rows={5}
            placeholder="Example: AI data-center capex accelerates while utilities start winning more power contracts."
            style={{
              width: '100%',
              resize: 'vertical',
              padding: 14,
              borderRadius: 16,
              border: '1px solid #cbd5e1',
              fontSize: 15,
              lineHeight: 1.5,
            }}
          />
        </label>

        <label style={{ display: 'grid', gap: 8 }}>
          <span style={{ fontWeight: 700, color: '#0f172a' }}>Optional focus tickers</span>
          <input
            value={focusTickers}
            onChange={(event) => setFocusTickers(event.target.value)}
            placeholder="Leave blank to scan the top-ranked local universe"
            style={{
              width: '100%',
              padding: 14,
              borderRadius: 16,
              border: '1px solid #cbd5e1',
              fontSize: 15,
            }}
          />
        </label>

        <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
          <button
            type="button"
            onClick={runScenario}
            disabled={isRunning}
            style={{
              border: 'none',
              background: isRunning ? '#94a3b8' : '#0f172a',
              color: '#fff',
              padding: '12px 18px',
              borderRadius: 14,
              fontWeight: 700,
              cursor: isRunning ? 'default' : 'pointer',
            }}
          >
            {isRunning ? 'Running scenario...' : 'Run scenario'}
          </button>
          <div style={{ color: '#64748b' }}>
            Blank focus list scans the top of your current universe. Filled focus list stress-tests only those names.
          </div>
        </div>

        {error ? <div style={{ color: '#b91c1c', fontWeight: 600 }}>{error}</div> : null}
      </section>

      {result ? (
        <>
          <section style={{ display: 'grid', gap: 14, gridTemplateColumns: '1.4fr 1fr' }}>
            <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: 20, padding: 20, display: 'grid', gap: 12 }}>
              <SectionTitle>Scenario Readout</SectionTitle>
              <div style={{ fontSize: 18, color: '#0f172a', fontWeight: 700 }}>{result.summary}</div>
              <div style={{ color: '#475569' }}>{result.narrative}</div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {result.detectedThemes.length ? (
                  result.detectedThemes.map((theme) => (
                    <span
                      key={theme.id}
                      style={{
                        padding: '6px 10px',
                        borderRadius: 999,
                        background: '#ecfeff',
                        border: '1px solid #bae6fd',
                        color: '#0f766e',
                        fontSize: 12,
                        fontWeight: 700,
                      }}
                    >
                      {theme.label}
                    </span>
                  ))
                ) : (
                  <span style={{ color: '#64748b' }}>No explicit theme match</span>
                )}
              </div>
              {result.missingSymbols.length ? (
                <div style={{ color: '#b45309' }}>Missing from local dataset: {result.missingSymbols.join(', ')}</div>
              ) : null}
            </div>

            <div style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: 20, padding: 20, display: 'grid', gap: 12 }}>
              <SectionTitle>Use It</SectionTitle>
              <Metric label="Mode" value={result.mode === 'focus' ? 'Focused names' : 'Universe scan'} />
              <Metric label="Symbols scored" value={String(result.scannedSymbols)} />
              <Metric label="Long ideas" value={String(result.topLongs.length)} />
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  onClick={syncTopLongsToPaper}
                  disabled={isPaperSyncing || topLongSymbols.length === 0}
                  style={{
                    border: 'none',
                    background: isPaperSyncing || topLongSymbols.length === 0 ? '#94a3b8' : '#166534',
                    color: '#fff',
                    padding: '11px 16px',
                    borderRadius: 14,
                    fontWeight: 700,
                    cursor: isPaperSyncing || topLongSymbols.length === 0 ? 'default' : 'pointer',
                  }}
                >
                  {isPaperSyncing ? 'Syncing...' : `Paper trade top ${Math.min(topLongSymbols.length, 5)} longs`}
                </button>
                <Link
                  href="/paper"
                  style={{
                    textDecoration: 'none',
                    padding: '11px 16px',
                    borderRadius: 14,
                    background: '#eff6ff',
                    color: '#1d4ed8',
                    fontWeight: 700,
                  }}
                >
                  Open Virtual Paper Trade
                </Link>
              </div>
              {paperStatus ? (
                <div style={{ color: '#334155', fontSize: 14 }}>
                  <div style={{ fontWeight: 700 }}>{paperStatus.message}</div>
                  {paperStatus.warnings?.length ? (
                    <ul style={{ margin: '8px 0 0', paddingLeft: 18 }}>
                      {paperStatus.warnings.map((warning) => (
                        <li key={warning}>{warning}</li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              ) : null}
            </div>
          </section>

          <section style={{ display: 'grid', gap: 12 }}>
            <SectionTitle>Best Long Candidates</SectionTitle>
            {result.topLongs.length ? (
              <div style={{ display: 'grid', gap: 14, gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))' }}>
                {result.topLongs.map((idea) => (
                  <IdeaCard key={`long-${idea.symbol}`} idea={idea} />
                ))}
              </div>
            ) : (
              <div style={{ color: '#64748b' }}>No convincing long ideas from this narrative.</div>
            )}
          </section>

          <section style={{ display: 'grid', gap: 12 }}>
            <SectionTitle>Hedges / Avoids</SectionTitle>
            {result.topHedges.length ? (
              <div style={{ display: 'grid', gap: 14, gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))' }}>
                {result.topHedges.map((idea) => (
                  <IdeaCard key={`short-${idea.symbol}`} idea={idea} />
                ))}
              </div>
            ) : (
              <div style={{ color: '#64748b' }}>This narrative did not surface a clear downside basket.</div>
            )}
          </section>

          {result.mode === 'focus' ? (
            <section style={{ display: 'grid', gap: 12 }}>
              <SectionTitle>Focused Names</SectionTitle>
              <div style={{ display: 'grid', gap: 14, gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))' }}>
                {result.ideas.map((idea) => (
                  <IdeaCard key={`focus-${idea.symbol}`} idea={idea} />
                ))}
              </div>
            </section>
          ) : null}

          {result.watchlist.length ? (
            <section style={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: 20, padding: 20, display: 'grid', gap: 10 }}>
              <SectionTitle>Method</SectionTitle>
              <ul style={{ margin: 0, paddingLeft: 18, color: '#475569' }}>
                {result.methodology.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </section>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
