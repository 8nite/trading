import { isMongoConfigured } from "@/lib/mongo";
import {
  getRegulatoryShadowView,
  isValidNoSchedule13DFilings,
  regulatoryShadowFreshness,
  type CotObservation,
  type RegulatoryShadowRun,
  type RegulatorySourceReport,
  type Schedule13DFiling,
} from "@/lib/regulatory-shadow";

export const dynamic = "force-dynamic";
export const revalidate = 0;

function fmtNumber(value: number | null | undefined, digits = 0): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtPercent(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? "—" : `${(value * 100).toFixed(1)}%`;
}

function shortHash(value: string): string {
  return `${value.slice(0, 10)}…${value.slice(-6)}`;
}

function badgeClass(status: string): string {
  if (status === "ok" || status === "fresh") return "up";
  if (status === "partial" || status === "stale") return "warn";
  if (status === "error") return "down";
  return "muted";
}

function SourceCard({
  label,
  source,
}: {
  label: string;
  source: RegulatorySourceReport;
}) {
  return (
    <div className="card p-3">
      <div className="text-xs uppercase tracking-wider text-fg-2 mb-2">{label}</div>
      <div className="flex items-center gap-2 mb-1">
        <span className={`badge ${badgeClass(source.status)}`}>{source.status}</span>
        <span className="font-mono text-sm">{source.received}/{source.requested}</span>
      </div>
      <div className="text-xs muted">
        {source.errors.length ? source.errors[0] : "source response recorded"}
      </div>
    </div>
  );
}

function CotTable({ rows }: { rows: CotObservation[] }) {
  return (
    <div className="card mb-3 overflow-x-auto">
      <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
        <span>CFTC COT positioning</span>
        <span className="normal-case tracking-normal">latest weekly disaggregated futures record</span>
      </div>
      {rows.length === 0 ? (
        <div className="p-3 text-sm muted">No COT observations have been ingested.</div>
      ) : (
        <table className="w-full text-xs">
          <thead className="text-fg-2 border-b border-line-1">
            <tr>
              <th className="text-left p-2 font-medium">Market</th>
              <th className="text-right p-2 font-medium">Report</th>
              <th className="text-right p-2 font-medium">MM Long</th>
              <th className="text-right p-2 font-medium">MM Short</th>
              <th className="text-right p-2 font-medium">MM Net</th>
              <th className="text-right p-2 font-medium">Net / OI</th>
              <th className="text-right p-2 font-medium">First seen</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr className="border-b border-line-1/60" key={`${row.market}:${row.report_date}`}>
                <td className="p-2">
                  <div>{row.market_label}</div>
                  <div className="muted font-mono">{row.contract_code}</div>
                </td>
                <td className="p-2 text-right font-mono">{row.report_date}</td>
                <td className="p-2 text-right font-mono">{fmtNumber(row.managed_money_long)}</td>
                <td className="p-2 text-right font-mono">{fmtNumber(row.managed_money_short)}</td>
                <td className={`p-2 text-right font-mono ${(row.managed_money_net ?? 0) > 0 ? "text-up" : (row.managed_money_net ?? 0) < 0 ? "text-down" : ""}`}>
                  {fmtNumber(row.managed_money_net)}
                </td>
                <td className="p-2 text-right font-mono">{fmtPercent(row.managed_money_net_pct_oi)}</td>
                <td className="p-2 text-right font-mono">{row.first_seen_at.replace("T", " ").replace("Z", "Z")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="p-3 text-xs muted leading-relaxed">
        COT <span className="font-mono">available_at</span> is the collector’s actual first-seen time.
        The normal Friday 15:30 ET release is stored separately as an estimate only, never as proven historical availability.
      </div>
    </div>
  );
}

function Schedule13DTable({ rows }: { rows: Schedule13DFiling[] }) {
  return (
    <div className="card mb-3 overflow-x-auto">
      <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
        <span>SEC Schedule 13D filings</span>
        <span className="normal-case tracking-normal">metadata only, newest first</span>
      </div>
      {rows.length === 0 ? (
        <div className="p-3 text-sm muted">No recent Schedule 13D or 13D/A filing for the selected Fund Manager universe.</div>
      ) : (
        <table className="w-full text-xs">
          <thead className="text-fg-2 border-b border-line-1">
            <tr>
              <th className="text-left p-2 font-medium">Ticker / issuer</th>
              <th className="text-left p-2 font-medium">Form</th>
              <th className="text-right p-2 font-medium">SEC accepted (UTC)</th>
              <th className="text-right p-2 font-medium">Filed</th>
              <th className="text-left p-2 font-medium">Accession</th>
              <th className="text-right p-2 font-medium">Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr className="border-b border-line-1/60" key={row.accession}>
                <td className="p-2">
                  <div className="font-mono text-fg-0">{row.ticker}</div>
                  <div className="muted">{row.issuer_name}</div>
                </td>
                <td className="p-2">{row.form}</td>
                <td className="p-2 text-right font-mono">{row.acceptance_at.replace("T", " ").replace("Z", "Z")}</td>
                <td className="p-2 text-right font-mono">{row.filing_date}</td>
                <td className="p-2 font-mono muted">{row.accession}</td>
                <td className="p-2 text-right">
                  <a
                    className="text-up hover:underline"
                    href={row.filing_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    filing
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="p-3 text-xs muted leading-relaxed">
        <span className="font-mono">available_at</span> equals SEC <span className="font-mono">acceptanceDateTime</span>.
        Ownership and activism text are intentionally not inferred in this phase.
      </div>
    </div>
  );
}

function RunsTable({ runs }: { runs: RegulatoryShadowRun[] }) {
  return (
    <div className="card overflow-x-auto">
      <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">
        Immutable collection runs
      </div>
      {runs.length === 0 ? (
        <div className="p-3 text-sm muted">No collection runs yet.</div>
      ) : (
        <table className="w-full text-xs">
          <thead className="text-fg-2 border-b border-line-1">
            <tr>
              <th className="text-left p-2 font-medium">Collected (UTC)</th>
              <th className="text-right p-2 font-medium">Universe</th>
              <th className="text-right p-2 font-medium">COT</th>
              <th className="text-right p-2 font-medium">13D</th>
              <th className="text-left p-2 font-medium">Run ID</th>
              <th className="text-left p-2 font-medium">Errors</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr className="border-b border-line-1/60" key={run.run_id}>
                <td className="p-2 font-mono">{run.collected_at.replace("T", " ").replace("Z", "Z")}</td>
                <td className="p-2 text-right font-mono">{run.universe.length}</td>
                <td className="p-2 text-right font-mono">{run.cot_observations.length}</td>
                <td className="p-2 text-right font-mono">{run.schedule_13d_filings.length}</td>
                <td className="p-2 font-mono muted" title={run.run_id}>{run.run_id.length > 36 ? `${run.run_id.slice(0, 36)}…` : run.run_id}</td>
                <td className="p-2 muted">{run.errors[0] ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export default async function RegulatoryDataPage() {
  if (!isMongoConfigured()) {
    return (
      <div className="card p-6">
        <div className="badge warn mb-3">pending</div>
        <div className="text-sm">MongoDB is not configured.</div>
      </div>
    );
  }

  const view = await getRegulatoryShadowView().catch(() => null);
  if (!view) {
    return (
      <div className="card p-6 border-down/40">
        <div className="badge down mb-3">unavailable</div>
        <div className="text-sm">The regulatory shadow collections could not be read.</div>
      </div>
    );
  }

  const freshness = regulatoryShadowFreshness(view.latest);
  const noFilings = isValidNoSchedule13DFilings(view.latest);
  return (
    <div>
      <div className="card p-3 mb-3 border-warn/50">
        <div className="flex flex-wrap gap-x-3 gap-y-1 items-center">
          <span className="badge warn">SHADOW ONLY</span>
          <span className="text-sm font-medium">Not used for Fund Manager scoring, debate, or orders.</span>
          <span className={`badge ${badgeClass(freshness)}`}>{freshness}</span>
        </div>
        <div className="text-xs muted mt-2">
          Public positioning and filing context is retained with point-in-time availability metadata for later research and replay.
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-3">
        <div className="card p-3">
          <div className="text-xs uppercase tracking-wider text-fg-2">Collected</div>
          <div className="font-mono text-sm mt-1">{view.latest?.collected_at ?? "—"}</div>
        </div>
        <div className="card p-3">
          <div className="text-xs uppercase tracking-wider text-fg-2">Universe</div>
          <div className="font-mono text-lg mt-1">{view.latest?.universe.length ?? 0}</div>
        </div>
        <div className="card p-3">
          <div className="text-xs uppercase tracking-wider text-fg-2">COT records</div>
          <div className="font-mono text-lg mt-1">{view.latest?.cot_count ?? 0}</div>
        </div>
        <div className="card p-3">
          <div className="text-xs uppercase tracking-wider text-fg-2">13D filings</div>
          <div className="font-mono text-lg mt-1">{view.latest?.schedule_13d_count ?? 0}</div>
        </div>
      </div>

      {view.latest && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-3">
          <SourceCard label="CFTC source" source={view.latest.source_status.cftc} />
          <SourceCard label="SEC source" source={view.latest.source_status.sec} />
        </div>
      )}

      {noFilings && (
        <div className="card p-3 mb-3 border-line-1 text-sm">
          SEC lookup completed successfully. No Schedule 13D filing appeared inside this run’s lookback window.
        </div>
      )}

      <CotTable rows={view.cot} />
      <Schedule13DTable rows={view.schedule13d} />
      <RunsTable runs={view.runs} />

      {(view.cot[0] || view.schedule13d[0]) && (
        <div className="text-xs muted mt-3 font-mono">
          Latest record hashes: {view.cot[0] ? `COT ${shortHash(view.cot[0].raw_sha256)}` : "COT —"}
          {view.schedule13d[0] ? ` · 13D ${shortHash(view.schedule13d[0].raw_sha256)}` : ""}
        </div>
      )}
    </div>
  );
}
