import { getLiveOpportunities, TOP_LAYER_SYSTEMS } from "@/lib/mirofish-top";
import { getFmMiroFishRuns, getFmMiroFishStatus } from "@/lib/fm-mirofish";
import { getMiroFishLatest } from "@/lib/mirofish";
import { getPolymarketAdvisorStatus } from "@/lib/polymarket";

export const dynamic = "force-dynamic";
export const revalidate = 0;

const MODE_BADGE: Record<string, string> = {
  "live-pilot": "warn",
  shadow: "muted",
  "context-only": "muted",
};

// Honest age: "12m ago", "3h ago", "5d ago", or "—" for missing/invalid stamps.
function ageAgo(value: unknown): string {
  const ts = value instanceof Date ? value.getTime() : Date.parse(String(value ?? ""));
  if (!Number.isFinite(ts)) return "—";
  const mins = Math.max(0, Math.round((Date.now() - ts) / 60000));
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

export default async function MiroFishTopPage() {
  const [report, fmStatus, hsiLatest, fmRuns, pmAdvisor] = await Promise.all([
    getLiveOpportunities().catch(() => null),
    getFmMiroFishStatus().catch(() => null),
    getMiroFishLatest().catch(() => null),
    getFmMiroFishRuns(14, 30).catch(() => []),
    getPolymarketAdvisorStatus().catch(() => null),
  ]);

  const ops = report?.opportunities ?? [];
  const live = ops.filter((o) => Date.parse(o.expires_at) > Date.now());
  const expiredCount = ops.length - live.length;

  const lastOk = fmRuns.find((r) => r.status === "ok");
  const lastErr = fmRuns.find((r) => r.status === "error" || r.status === "quarantined");
  const gatewayDetail = fmStatus?.services.find((x) => /gateway/i.test(x.name))?.detail;

  return (
    <div>
      <div className="card p-3 mb-3">
        <div className="text-xs font-mono">
          <span className="badge warn">PAPER DECISION ENGINES + ADVISORY HOOKS</span>{" "}
          <span className="muted">
            MiroFish now feeds bounded Fund Manager, HSI Options, and Polymarket paper decisions.
            The hooks below remain review requests; each engine validates freshness and provenance before influence.
          </span>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3 mb-3">
        {TOP_LAYER_SYSTEMS.map((s) => (
          <div key={s.system} className="card p-3">
            <div className="flex items-center justify-between mb-1">
              <span className="text-xs">{s.label}</span>
              <span className={`badge ${MODE_BADGE[s.mode] ?? "muted"}`}>{s.mode}</span>
            </div>
            <div className="muted text-xs mb-1">{s.detail}</div>
            <div className="text-xs font-mono muted">kill: {s.kill_switch}</div>
            {s.system === "fund-manager" && (
              <>
                <div className="text-xs font-mono mt-1">
                  gateway: {fmStatus ? fmStatus.services.map((x) => `${x.name}=${x.up ? "up" : "down"}`).join(", ") : "—"}
                </div>
                <div className="text-xs font-mono mt-1 muted">
                  heartbeat {fmStatus ? ageAgo(fmStatus.checked_at) : "—"}
                  {gatewayDetail ? ` · ${gatewayDetail}` : ""}
                </div>
                <div className="text-xs font-mono mt-1 muted">
                  last ok {lastOk ? `${lastOk.date} (${ageAgo(lastOk.generated_at)})` : "none in 14d"}
                  {" · "}last error {lastErr ? `${lastErr.date} (${ageAgo(lastErr.generated_at)})` : "none in 14d"}
                </div>
              </>
            )}
            {s.system === "hsi" && (
              <>
                <div className="text-xs font-mono mt-1">
                  rehearsal: {hsiLatest ? `${hsiLatest.date} gate=${hsiLatest.gate?.action ?? "—"} (${ageAgo(hsiLatest.generated_at)})` : "none yet"}
                </div>
                <div className="text-xs font-mono mt-1 muted">
                  target {hsiLatest?.target_session ?? "—"} · seed {hsiLatest?.seed?.stale_seed === false ? "fresh" : "stale/unknown"}
                  {hsiLatest?.seed?.sha256 ? ` · ${hsiLatest.seed.sha256.slice(0, 10)}…` : ""}
                </div>
              </>
            )}
            {s.system === "polymarket" && (
              <div className="text-xs font-mono mt-1">
                advisor: {pmAdvisor?.effective_mode ?? "unavailable"}
                {pmAdvisor?.latest ? ` · ${pmAdvisor.latest.state} · ${pmAdvisor.latest.forecasts.BTC.p_up.toFixed(2)} BTC / ${pmAdvisor.latest.forecasts.ETH.p_up.toFixed(2)} ETH` : " · no artifact"}
                {pmAdvisor?.latest ? ` · ${ageAgo(pmAdvisor.latest.generated_at)}` : ""}
              </div>
            )}
            {s.system === "mt4" && (
              <div className="text-xs font-mono mt-1">simulation: none — event hooks only</div>
            )}
          </div>
        ))}
      </div>

      {fmStatus?.watchdog && (
        <div className="card p-3 mb-3">
          <div className="text-xs mb-1">Expected-slot watchdog <span className="muted font-mono">checked {ageAgo(fmStatus.watchdog.checked_at)}</span></div>
          <div className="flex flex-wrap gap-2">
            {Object.entries(fmStatus.watchdog.slots).map(([system, slot]) => (
              <span key={system} className={`badge ${["ok", "clean_skip", "not_due"].includes(slot.state) ? "up" : ["running", "pending"].includes(slot.state) ? "warn" : "down"}`} title={slot.detail}>
                {system}: {slot.state}{slot.session ? ` (${slot.session})` : ""}
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="card p-3">
        <div className="flex items-center justify-between mb-2">
          <span className="text-xs">Opportunity hooks ({live.length} live{expiredCount > 0 ? `, ${expiredCount} expired hidden` : ""})</span>
          <span className="muted text-xs font-mono">
            {report ? `as of ${report.generated_at.slice(0, 19).replace("T", " ")}Z` : "unavailable"}
          </span>
        </div>
        {live.length === 0 ? (
          <div className="muted text-xs">No live review requests. HOLD is a valid state — no trade is owed.</div>
        ) : (
          <table className="tight">
            <thead>
              <tr>
                <th>System</th>
                <th>Kind</th>
                <th>Instrument</th>
                <th>Title</th>
                <th>Expires</th>
              </tr>
            </thead>
            <tbody>
              {live.map((o) => (
                <tr key={o._id}>
                  <td className="muted text-xs font-mono">{o.system}</td>
                  <td>
                    <span className={`badge ${o.severity === "high" ? "down" : o.severity === "watch" ? "warn" : "muted"}`}>
                      {o.kind}
                    </span>
                  </td>
                  <td className="font-mono">{o.instrument}</td>
                  <td className="text-xs">{o.title}</td>
                  <td className="muted text-xs font-mono num">{o.expires_at.slice(0, 16).replace("T", " ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {live.length > 0 && (
          <div className="mt-2">
            {live.map((o) => (
              <div key={`${o._id}-detail`} className="muted text-xs mb-1">
                <span className="font-mono">{o.instrument}</span> — {o.detail}{" "}
                <span className="font-mono">[{o.evidence.sources.join(", ") || "no sources"}]</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
