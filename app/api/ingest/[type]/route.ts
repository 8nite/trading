import { NextResponse } from "next/server";
import { getDb } from "@/lib/mongo";
import {
  cotNaturalId,
  immutableWriteAction,
  normalizeRegulatoryShadowPayload,
  schedule13dNaturalId,
} from "@/lib/regulatory-shadow";

export const dynamic = "force-dynamic";

const INGEST_KEY = process.env.INGEST_API_KEY || "";

// Deterministic JSON stringify for replay-equality checks (sorted keys).
function canonicalJson(v: unknown): string {
  if (v === null || v === undefined || typeof v !== "object") return JSON.stringify(v ?? null);
  if (Array.isArray(v)) return `[${v.map(canonicalJson).join(",")}]`;
  const o = v as Record<string, unknown>;
  return `{${Object.keys(o).sort().map((k) => `${JSON.stringify(k)}:${canonicalJson(o[k])}`).join(",")}}`;
}

export async function POST(req: Request, { params }: { params: { type: string } }) {
  // Auth — fail-closed: missing server key never allows writes.
  const headerKey = req.headers.get("x-api-key") || "";
  if (!INGEST_KEY || headerKey !== INGEST_KEY) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }

  const type = params.type;
  const body = await req.json().catch(() => null);
  if (!body) return NextResponse.json({ error: "invalid JSON body" }, { status: 400 });

  try {
    const db = await getDb();
    const now = new Date();

    if (type === "hsi") {
      // Body: { date: "2026-07-22", trades: [{ts, ...}], state: [{id, data}] }
      if (body.date) {
        await db.collection("hsi_trades").updateOne(
          { _id: body.date },
          { $set: { _id: body.date, trades: body.trades ?? [], pushedAt: now } },
          { upsert: true },
        );
      }
      if (Array.isArray(body.state)) {
        for (const s of body.state) {
          await db.collection("hsi_state").updateOne(
            { _id: s.id },
            { $set: { _id: s.id, data: s.data, pushedAt: now } },
            { upsert: true },
          );
        }
      }
      // IV history + news sentiment tails (time-series, pushed on the most-recent
      // day's payload). Fan into their own collections, keyed by timestamp so
      // daily re-pushes dedupe idempotently.
      let ivCount = 0;
      if (Array.isArray(body.iv)) {
        const ops = [];
        for (const r of body.iv) {
          const id = r.ts ?? r.timestamp ?? null;
          if (id == null) continue;
          ops.push({
            updateOne: {
              filter: { _id: id },
              update: { $set: { _id: id, ...r, pushedAt: now } },
              upsert: true,
            },
          });
        }
        if (ops.length > 0) {
          await db.collection("hsi_iv").bulkWrite(ops, { ordered: false });
          ivCount = ops.length;
        }
      }
      let sentCount = 0;
      if (Array.isArray(body.sentiment)) {
        const ops = [];
        for (const r of body.sentiment) {
          const id = r.timestamp ?? r.ts ?? null;
          if (id == null) continue;
          ops.push({
            updateOne: {
              filter: { _id: id },
              update: { $set: { _id: id, ...r, pushedAt: now } },
              upsert: true,
            },
          });
        }
        if (ops.length > 0) {
          await db.collection("hsi_sentiment").bulkWrite(ops, { ordered: false });
          sentCount = ops.length;
        }
      }
      // Watcher budget (replaceable read model, same pattern as
      // regulatory_shadow_status:latest). explore_budget.json is attached to
      // the most-recent day payload by push-hsi.py; daily re-push upserts idempotently.
      let budgetCount = 0;
      if (body.explore_budget && typeof body.explore_budget === "object") {
        await db.collection("hsi_state").updateOne(
          { _id: "explore_budget" as any },
          { $set: { _id: "explore_budget", data: body.explore_budget, pushedAt: now } },
          { upsert: true },
        );
        budgetCount = 1;
      }
      return NextResponse.json({ ok: true, date: body.date, trades: body.trades?.length ?? 0, state: body.state?.length ?? 0, iv: ivCount, sentiment: sentCount, explore_budget: budgetCount });
    }

    if (type === "stocks") {
      // Body: { asOf: "2026-07-22", summary: {...}, topStocks: [{symbol, score, ...}], quotes: {symbol: {close, date}}, marketQuotes: {symbol: {series, close, previousClose, asOf}} }
      const id = body.asOf || new Date().toISOString().slice(0, 10);
      await db.collection("stocks_snapshots").updateOne(
        { _id: id },
        // marketQuotes feeds /api/market SPY/QQQ benchmark quotes — dropping
        // it left the overview equities group "no sqlite" on k8s.
        { $set: { _id: id, summary: body.summary ?? {}, topStocks: body.topStocks ?? [], quotes: body.quotes ?? {}, marketQuotes: body.marketQuotes ?? {}, pushedAt: now } },
        { upsert: true },
      );
      return NextResponse.json({ ok: true, asOf: id, topStocks: body.topStocks?.length ?? 0, marketQuotes: Object.keys(body.marketQuotes ?? {}).length });
    }

    if (type === "social") {
      // Social trading impact. Body: { asOf, tickers: [{symbol, msgs, bull,
      //   bear, neutral, polarity, svc, volumeChange, sentimentChange, spike,
      //   crowd, gdeltTone, sources[]}], messages: [{id, symbol, body,
      //   sentiment, created_at, source}], meta: {universe, sources, errors} }
      const asOf = body.asOf ?? new Date().toISOString();
      const date = body.date ?? asOf.slice(0, 10);
      const tickers = Array.isArray(body.tickers) ? body.tickers.slice(0, 500) : [];
      const messages = Array.isArray(body.messages) ? body.messages.slice(0, 2000) : [];
      const meta = body.meta ?? { universe: 0, sources: [], errors: [] };

      await db.collection("social_snapshot").updateOne(
        { _id: "latest" as any },
        { $set: { _id: "latest", asOf, date, tickers, meta, pushedAt: now } },
        { upsert: true },
      );

      let dailyCount = 0;
      for (const t of tickers) {
        if (!t.symbol) continue;
        const id = `${t.symbol.toUpperCase()}:${date}`;
        await db.collection("social_daily").updateOne(
          { _id: id as any },
          {
            $set: {
              _id: id,
              symbol: t.symbol.toUpperCase(),
              date,
              msgs: t.msgs ?? 0,
              bull: t.bull ?? 0,
              bear: t.bear ?? 0,
              neutral: t.neutral ?? 0,
              polarity: t.polarity ?? null,
              svc: t.svc ?? null,
              volumeChange: t.volumeChange ?? null,
              sentimentChange: t.sentimentChange ?? null,
              spike: !!t.spike,
              crowd: !!t.crowd,
              gdeltTone: t.gdeltTone ?? null,
              mt4Symbol: t.mt4Symbol ?? null,
              sources: Array.isArray(t.sources) ? t.sources : [],
              asOf,
              pushedAt: now,
            },
          },
          { upsert: true },
        );
        dailyCount++;
      }

      let msgCount = 0;
      if (messages.length > 0) {
        const ops = messages.map((m: any) => ({
          updateOne: {
            filter: { _id: String(m.id) as any },
            update: {
              $set: {
                _id: String(m.id),
                symbol: String(m.symbol ?? "").toUpperCase(),
                body: String(m.body ?? "").slice(0, 400),
                sentiment: ["bullish", "bearish", "neutral"].includes(m.sentiment) ? m.sentiment : null,
                created_at: m.created_at ?? null,
                source: String(m.source ?? "stocktwits").slice(0, 40),
                pushedAt: now,
              },
            },
            upsert: true,
          },
        }));
        await db.collection("social_messages").bulkWrite(ops, { ordered: false });
        msgCount = ops.length;
      }

      return NextResponse.json({ ok: true, asOf, tickers: dailyCount, messages: msgCount });
    }

    if (type === "hsi-social") {
      // HSI HK social (guba) — mirrors the `social` branch but separate
      // collections so HK lexicon sentiment never mixes with StockTwits SVC.
      // Body: { asOf, date, tickers: [{symbol, name, msgs, bull, bear,
      //   neutral, polarity, volumeChange, svc, spike, crowd, engagement,
      //   sources[]}], messages: [{id, symbol, body, sentiment, created_at,
      //   source}], meta: {universe, sources, errors} }
      const asOf = body.asOf ?? new Date().toISOString();
      const date = body.date ?? asOf.slice(0, 10);
      const tickers = Array.isArray(body.tickers) ? body.tickers.slice(0, 100) : [];
      const messages = Array.isArray(body.messages) ? body.messages.slice(0, 1000) : [];
      const meta = body.meta ?? { universe: 0, sources: [], errors: [] };

      await db.collection("hsi_social_snapshot").updateOne(
        { _id: "latest" as any },
        { $set: { _id: "latest", asOf, date, tickers, meta, pushedAt: now } },
        { upsert: true },
      );

      let dailyCount = 0;
      for (const t of tickers) {
        if (!t.symbol) continue;
        const id = `${String(t.symbol).padStart(5, "0")}:${date}`;
        await db.collection("hsi_social_daily").updateOne(
          { _id: id as any },
          {
            $set: {
              _id: id,
              symbol: String(t.symbol).padStart(5, "0"),
              name: t.name ?? null,
              date,
              msgs: t.msgs ?? 0,
              bull: t.bull ?? 0,
              bear: t.bear ?? 0,
              neutral: t.neutral ?? 0,
              polarity: t.polarity ?? null,
              volumeChange: t.volumeChange ?? null,
              svc: t.svc ?? null,
              spike: !!t.spike,
              crowd: !!t.crowd,
              engagement: t.engagement ?? null,
              sources: Array.isArray(t.sources) ? t.sources : [],
              asOf,
              pushedAt: now,
            },
          },
          { upsert: true },
        );
        dailyCount++;
      }

      let msgCount = 0;
      if (messages.length > 0) {
        const ops = messages.map((m: any) => ({
          updateOne: {
            filter: { _id: String(m.id) as any },
            update: {
              $set: {
                _id: String(m.id),
                symbol: String(m.symbol ?? ""),
                body: String(m.body ?? "").slice(0, 400),
                sentiment: ["bullish", "bearish", "neutral"].includes(m.sentiment) ? m.sentiment : null,
                created_at: m.created_at ?? null,
                source: String(m.source ?? "guba").slice(0, 40),
                pushedAt: now,
              },
            },
            upsert: true,
          },
        }));
        await db.collection("hsi_social_messages").bulkWrite(ops, { ordered: false });
        msgCount = ops.length;
      }

      return NextResponse.json({ ok: true, asOf, tickers: dailyCount, messages: msgCount });
    }

    if (type === "mirofish") {
      // HSI MiroFish rehearsal. History keeps every run; only a complete,
      // decision-grade, dashboard-delivered run may replace the latest snapshot.
      const { isDecisionGradeMiroFishRun } = await import("@/lib/mirofish");
      if (body.status === "ok" && !isDecisionGradeMiroFishRun(body)) {
        return NextResponse.json({ error: "invalid decision-grade MiroFish run" }, { status: 400 });
      }
      const doc = {
        schema_version: body.schema_version ?? null,
        run_id: body.run_id ?? null,
        date: body.date ?? new Date().toISOString().slice(0, 10),
        run_session: body.run_session ?? null,
        target_session: body.target_session ?? null,
        generated_at: body.generated_at ?? new Date().toISOString(),
        status: ["ok", "error", "dryrun"].includes(body.status) ? body.status : "error",
        synthetic: body.synthetic === true,
        decision_grade: body.decision_grade === true,
        dashboard_delivered: body.dashboard_delivered === true,
        simulation_id: body.simulation_id ?? null,
        project_id: body.project_id ?? null,
        verdict: body.verdict ?? null,
        gate: body.gate ?? null,
        run: body.run ?? null,
        seed: body.seed ?? null,
        summary: String(body.summary ?? "").slice(0, 400),
        report_md: body.report_md ? String(body.report_md).slice(0, 20000) : null,
        errors: Array.isArray(body.errors) ? body.errors.slice(0, 10).map(String) : [],
        pushedAt: now,
      };
      const id = `${doc.date}:${doc.simulation_id ?? doc.generated_at}`;
      await db.collection("mirofish_runs").updateOne(
        { _id: id as any },
        { $set: { _id: id, ...doc } },
        { upsert: true },
      );
      if (isDecisionGradeMiroFishRun(doc)) {
        await db.collection("mirofish_snapshot").updateOne(
          { _id: "latest" as any },
          { $set: { _id: "latest", ...doc } },
          { upsert: true },
        );
      }
      return NextResponse.json({ ok: true, id, status: doc.status, gate: doc.gate?.action ?? null });
    }

    if (type === "mirofish-opportunity") {
      // MiroFish top-layer hook call (advisory ONLY — review requests, never
      // orders). Host runners POST a candidate after a rehearsal; the
      // dashboard stores it as a reviewable item with a stable dedupe key and
      // an expiry. Expired or execution-shaped payloads are rejected.
      // Body: { system: fund-manager|mt4|hsi, kind, instrument, session?,
      //   title, detail, expires_at (ISO, future), evidence?, severity?,
      //   invalidation_conditions? }
      const { validateIngestedOpportunity } = await import("@/lib/mirofish-top");
      const { errors, doc } = validateIngestedOpportunity(body);
      if (!doc) {
        return NextResponse.json({ error: errors.join("; ") || "invalid opportunity" }, { status: 400 });
      }
      await db.collection("mirofish_opportunities").updateOne(
        { _id: doc._id as any },
        { $set: { ...doc, pushedAt: now } },
        { upsert: true },
      );
      return NextResponse.json({ ok: true, id: doc._id, system: doc.system, kind: doc.kind });
    }

    if (type === "decision-trace") {
      // Full decision-input trace — one doc per evaluated decision so every
      // trade/skip/block is attributable to the exact input vector + config
      // that produced it (tunable for fine-tuning). Dedup by _id.
      // Body: { traces: [{id, ts, system, symbol, decision, reason, inputs{...},
      //   config{...}, outcome_ref, outcome}] }
      const traces = Array.isArray(body.traces) ? body.traces.slice(0, 500) : [];
      const ops = traces.map((t: any) => ({
        updateOne: {
          filter: { _id: String(t.id) as any },
          update: {
            $set: {
              _id: String(t.id),
              ts: t.ts ?? new Date().toISOString(),
              // Emitted by social-signals.py on every trace (design principle 6)
              // and previously dropped here — kept now so rows are timestampable
              // even when ts came from a different clock domain.
              as_of: t.as_of ?? null,
              system: String(t.system ?? "unknown").slice(0, 40),
              symbol: String(t.symbol ?? "").slice(0, 40),
              decision: String(t.decision ?? "").slice(0, 40),
              reason: String(t.reason ?? "").slice(0, 200),
              inputs: t.inputs ?? {},
              config: t.config ?? {},
              outcome_ref: t.outcome_ref ?? null,
              outcome: t.outcome ?? null,
              pushedAt: now,
            },
          },
          upsert: true,
        },
      }));
      if (ops.length > 0) {
        await db.collection("decision_traces").bulkWrite(ops, { ordered: false });
      }
      return NextResponse.json({ ok: true, traces: ops.length });
    }

    if (type === "social-trades") {
      // Social-triggered trade state from scripts/social-signals.py.
      // Body: { asOf, dryrun, readings: {MT4SYM: {...}}, trades: [{signal_id,
      //   symbol, direction, timeframe, entry, sl, tp, svc_at_entry,
      //   polarity_at_entry, triggered_at, expires_at, status, closed_at,
      //   close_reason}] }
      const asOf = body.asOf ?? new Date().toISOString();
      const trades = Array.isArray(body.trades) ? body.trades : [];
      const readings = body.readings ?? {};
      await db.collection("social_trades").updateOne(
        { _id: "state" as any },
        {
          $set: {
            _id: "state",
            asOf,
            // social-signals.py emits both asOf and as_of; keep the snake_case
            // copy too (was dropped — documented friction in social-gates-v3).
            as_of: body.as_of ?? null,
            dryrun: body.dryrun !== false,
            // was dropped here — buildPublishFailureItem reads it from state
            publish_failures: body.publish_failures ?? 0,
            trades,
            readings,
            pushedAt: now,
          },
        },
        { upsert: true },
      );
      return NextResponse.json({ ok: true, trades: trades.length, dryrun: body.dryrun !== false });
    }

    if (type === "brief") {
      // AI Team brief. Body: { system, phase, date, generated_at, status,
      //   behavior_status, headline, summary[], metrics{}, decisions[],
      //   memory_path, errors[], health_checks[], anomalies[], fix_attempts[], pending_approvals[] }
      const { saveBrief } = await import("@/lib/ai-team");
      const brief = {
        system: body.system,
        phase: body.phase || null,
        date: body.date ?? new Date().toISOString().slice(0, 10),
        generated_at: body.generated_at ?? new Date().toISOString(),
        status: body.status ?? "ok",
        behavior_status: body.behavior_status ?? "ok",
        headline: String(body.headline ?? "").slice(0, 200),
        summary: Array.isArray(body.summary) ? body.summary.slice(0, 5).map(String) : [],
        metrics: body.metrics ?? {},
        decisions: Array.isArray(body.decisions) ? body.decisions.slice(0, 10).map(String) : [],
        memory_path: String(body.memory_path ?? "").slice(0, 500),
        errors: Array.isArray(body.errors) ? body.errors.slice(0, 10).map(String) : [],
        health_checks: Array.isArray(body.health_checks) ? body.health_checks.slice(0, 30) : [],
        anomalies: Array.isArray(body.anomalies) ? body.anomalies.slice(0, 8).map(String) : [],
        fix_attempts: Array.isArray(body.fix_attempts) ? body.fix_attempts.slice(0, 20) : [],
      };
      const approvals = Array.isArray(body.pending_approvals) ? body.pending_approvals : [];
      const res = await saveBrief(brief, approvals);
      return NextResponse.json({ ok: true, ...res });
    }

    if (type === "decision") {
      // AI Team LLM trading decision (muse-spark-1.3-contributor, one job per system).
      // Body: { system, date, generated_at, model, variant?, rules_hash?, run_settings?,
      //   as_of?, adjudication?, memory_path, market_context, rules_checked[],
      //   decisions[{symbol,action,confidence,size_hint,
      //   rationale,risk_flags[]}], overall, summary, errors[] }
      const { saveDecision } = await import("@/lib/ai-team");
      const OVERALL = ["BUY", "SELL", "HOLD", "CALL", "PUT", "REVIEW"];
      const rawSettings = body.run_settings;
      const run_settings =
        rawSettings && typeof rawSettings === "object" && !Array.isArray(rawSettings)
          ? Object.fromEntries(
              Object.entries(rawSettings as Record<string, unknown>)
                .filter(([k, v]) => typeof v === "string" && !/url|key|token|secret|password|auth/i.test(k))
                .slice(0, 12)
                .map(([k, v]) => [k.slice(0, 40), (v as string).slice(0, 120)]),
            )
          : undefined;
      const decision = {
        system: body.system,
        date: body.date ?? new Date().toISOString().slice(0, 10),
        generated_at: body.generated_at ?? new Date().toISOString(),
        model: String(body.model ?? "opencode-go/muse-spark-1.3-contributor").slice(0, 120),
        ...(body.variant != null && String(body.variant) !== "-" ? { variant: String(body.variant).slice(0, 40) } : {}),
        ...(body.rules_hash != null && String(body.rules_hash) !== "-" ? { rules_hash: String(body.rules_hash).slice(0, 40) } : {}),
        ...(typeof body.as_of === "string" && /^\d{4}-\d{2}-\d{2}$/.test(body.as_of) ? { as_of: body.as_of } : {}),
        ...(body.adjudication && typeof body.adjudication === "object" && !Array.isArray(body.adjudication) &&
          ["confirm", "challenge", "uncontested", "skipped"].includes((body.adjudication as any).verdict)
          ? { adjudication: body.adjudication } : {}),
        ...(run_settings && Object.keys(run_settings).length > 0 ? { run_settings } : {}),
        memory_path: String(body.memory_path ?? "").slice(0, 500),
        market_context: String(body.market_context ?? "").slice(0, 600),
        rules_checked: Array.isArray(body.rules_checked) ? body.rules_checked.slice(0, 30) : [],
        decisions: Array.isArray(body.decisions) ? body.decisions.slice(0, 30) : [],
        overall: OVERALL.includes(body.overall) ? body.overall : "HOLD",
        summary: String(body.summary ?? "").slice(0, 800),
        errors: Array.isArray(body.errors) ? body.errors.slice(0, 10).map(String) : [],
      };
      const res = await saveDecision(decision);
      return NextResponse.json({ ok: true, ...res });
    }

    if (type === "fm-mirofish") {
      // FM MiroFish run + forecast (LIVE PILOT — bounded ≤10% BUY reduction only).
      // Body: { date, generated_at, status: ok|error|dryrun|quarantined, run_id,
      //   simulation_id, project_id, forecast{...v1 schema}, validation_errors[],
      //   snapshot{sha256, session_date}, sim{rounds,actions,runner_status},
      //   usage_delta{requests,input_tokens,output_tokens,gateway_stopped},
      //   summary, errors[] }
      const statusOk = ["ok", "error", "dryrun", "quarantined"].includes(body.status);
      const doc = {
        date: body.date ?? new Date().toISOString().slice(0, 10),
        generated_at: body.generated_at ?? new Date().toISOString(),
        status: statusOk ? body.status : "error",
        run_id: body.run_id ?? null,
        simulation_id: body.simulation_id ?? null,
        project_id: body.project_id ?? null,
        forecast: body.forecast ?? null,
        validation_errors: Array.isArray(body.validation_errors) ? body.validation_errors.slice(0, 20).map(String) : [],
        snapshot: body.snapshot ?? null,
        sim: body.sim ?? null,
        usage_delta: body.usage_delta ?? null,
        summary: String(body.summary ?? "").slice(0, 400),
        errors: Array.isArray(body.errors) ? body.errors.slice(0, 10).map(String) : [],
        pushedAt: now,
      };
      const id = `${doc.date}:${doc.run_id ?? doc.generated_at}`;
      // Runs are immutable audit records: insert-only (a retry with the same
      // run_id is a no-op, never an update — the embedded forecast can't drift).
      const runs = db.collection("fm_mirofish_runs");
      const existingRun = await runs.findOne({ _id: id as any });
      if (!existingRun) {
        await runs.insertOne({ _id: id as any, ...doc } as any);
      }
      // Forecasts are immutable (plan §7) with the natural identity
      // (target, session_date, schema_version): an identical replay is
      // idempotent, conflicting content is rejected, forecast_id kept as data.
      if (doc.status === "ok" && doc.forecast?.forecast_id) {
        const fc = doc.forecast;
        const naturalId =
          `${fc.target ?? "SPY"}:${fc.session_date ?? doc.date}:${fc.schema_version}`;
        const canonical = db.collection("fm_mirofish_forecasts");
        const existingFc = await canonical.findOne({ _id: naturalId as any });
        if (existingFc) {
          if (canonicalJson((existingFc as any).forecast ?? {}) !== canonicalJson(fc)) {
            return NextResponse.json(
              { error: "conflicting forecast for (target, session_date, schema_version)",
                id: naturalId },
              { status: 409 },
            );
          }
        } else {
          await canonical.insertOne({
            _id: naturalId,
            forecast_id: String(fc.forecast_id),
            forecast: fc,
            pushedAt: now,
          } as any);
        }
      }
      return NextResponse.json({ ok: true, id, status: doc.status });
    }

    if (type === "mirofish-watchdog") {
      const rawSlots = body.slots && typeof body.slots === "object" ? body.slots : {};
      const slots = Object.fromEntries(
        Object.entries(rawSlots)
          .filter(([system, slot]) =>
            ["fund-manager", "hsi", "polymarket", "mt4"].includes(system)
            && slot && typeof slot === "object"
            && typeof (slot as any).state === "string")
          .slice(0, 4)
          .map(([system, slot]) => [system, {
            state: String((slot as any).state).slice(0, 40),
            session: (slot as any).session == null ? null : String((slot as any).session).slice(0, 40),
            detail: (slot as any).detail == null ? "" : String((slot as any).detail).slice(0, 300),
            job_id: (slot as any).job_id == null ? null : String((slot as any).job_id).slice(0, 80),
            last_run_at: (slot as any).last_run_at == null ? null : String((slot as any).last_run_at).slice(0, 40),
          }]),
      );
      const doc = {
        checked_at: body.checked_at ?? new Date().toISOString(),
        slots,
        retries: Array.isArray(body.retries) ? body.retries.slice(0, 20) : [],
        pushedAt: now,
      };
      await db.collection("mirofish_watchdog").updateOne(
        { _id: "latest" as any },
        { $set: { _id: "latest", ...doc } },
        { upsert: true },
      );
      return NextResponse.json({ ok: true, slots: Object.keys(slots).length });
    }

    if (type === "fm-mirofish-status") {
      // Host-side service heartbeat for the MiroFish shadow stack (gateway,
      // zep_local, sidecar). Pushed by upstream/financial-assistance/scripts/mirofish/fm_mirofish_status.py —
      // the k8s pod cannot probe host services directly.
      // Body: { services: [...], checked_at, guard_enabled, quota_auth_blocked?,
      //   watchdog?: { checked_at, slots: {...}, retries: [...] } }
      const services = Array.isArray(body.services) ? body.services.slice(0, 10) : [];
      await db.collection("fm_mirofish_status").updateOne(
        { _id: "latest" as any },
        {
          $set: {
            _id: "latest",
            services,
            guard_enabled: !!body.guard_enabled,
            quota_auth_blocked: body.quota_auth_blocked === true,
            checked_at: body.checked_at ?? new Date().toISOString(),
            ...(body.watchdog && typeof body.watchdog === "object"
              ? { watchdog: body.watchdog }
              : {}),
            pushedAt: now,
          },
        },
        { upsert: true },
      );
      return NextResponse.json({ ok: true, services: services.length });
    }

    if (type === "fm-mirofish-outcome") {
      // Resolved forecast outcomes (T+1/T+5/T+20 vs official closes + frozen baselines).
      // Body: { outcomes: [{id, forecast_id, run_id, target, horizon, session_date,
      //   resolved_for_session, realized_return_bps, realized_up, prob_up,
      //   expected_return_bps, p10_return_bps, p90_return_bps, baselines, resolved_at}] }
      const outcomes = Array.isArray(body.outcomes) ? body.outcomes.slice(0, 100) : [];
      const ops = outcomes
        .filter((o: any) => o?.id && o?.forecast_id)
        .map((o: any) => ({
          updateOne: {
            filter: { _id: String(o.id) as any },
            update: {
              $set: {
                _id: String(o.id),
                forecast_id: String(o.forecast_id),
                run_id: o.run_id ?? null,
                target: String(o.target ?? "SPY").slice(0, 20),
                horizon: ["t1", "t5", "t20"].includes(o.horizon) ? o.horizon : "t1",
                session_date: o.session_date ?? null,
                resolved_for_session: o.resolved_for_session ?? null,
                realized_return_bps: o.realized_return_bps ?? null,
                realized_up: !!o.realized_up,
                prob_up: o.prob_up ?? null,
                expected_return_bps: o.expected_return_bps ?? null,
                p10_return_bps: o.p10_return_bps ?? null,
                p90_return_bps: o.p90_return_bps ?? null,
                baselines: o.baselines ?? {},
                resolved_at: o.resolved_at ?? new Date().toISOString(),
                pushedAt: now,
              },
            },
            upsert: true,
          },
        }));
      if (ops.length > 0) {
        await db.collection("fm_mirofish_outcomes").bulkWrite(ops, { ordered: false });
      }
      return NextResponse.json({ ok: true, outcomes: ops.length });
    }

    if (type === "mt4-mirofish") {
      if (body.schema_version !== "mt4-mirofish/v1" || !body.run_id || !body.forecasts || typeof body.forecasts !== "object") {
        return NextResponse.json({ error: "invalid mt4-mirofish payload" }, { status: 400 });
      }
      const runId = String(body.run_id).slice(0, 80);
      await db.collection("mt4_mirofish_runs").updateOne(
        { _id: runId as any },
        { $set: { _id: runId, ...body, pushedAt: now } },
        { upsert: true },
      );
      await db.collection("mt4_mirofish").updateOne(
        { _id: "latest" as any },
        { $set: { _id: "latest", ...body, pushedAt: now } },
        { upsert: true },
      );
      return NextResponse.json({ ok: true, run_id: runId });
    }

    if (type === "mt4-context") {
      await db.collection("mt4_context").updateOne(
        { _id: "latest" as any },
        {
          $set: {
            _id: "latest",
            news: body.news ?? {},
            benchmarks: body.benchmarks ?? {},
            mirofish_run_id: body.mirofish?.run_id ?? null,
            updatedAt: body.updated_at ?? now.toISOString(),
            pushedAt: now,
          },
        },
        { upsert: true },
      );
      return NextResponse.json({ ok: true });
    }

    if (type === "regulatory-shadow") {
      // CFTC COT and SEC Schedule 13D collection. These data are intentionally
      // isolated from Fund Manager scoring, debate, and order paths.
      let payload;
      try {
        payload = normalizeRegulatoryShadowPayload(body);
      } catch (error: any) {
        return NextResponse.json({ error: error?.message ?? "invalid regulatory-shadow payload" }, { status: 400 });
      }

      const run = {
        _id: `run:${payload.run_id}`,
        ...payload,
      };
      const observations = [
        ...payload.cot_observations.map((observation) => ({
          _id: cotNaturalId(observation),
          ...observation,
        })),
        ...payload.schedule_13d_filings.map((filing) => ({
          _id: schedule13dNaturalId(filing),
          ...filing,
        })),
      ];
      const runs = db.collection("regulatory_shadow_runs");
      const canonical = db.collection("regulatory_shadow_observations");

      // Check the complete write set before inserting any record, so a
      // conflicting immutable observation never leaves a partial run behind.
      const [existingRun, ...existingObservations] = await Promise.all([
        runs.findOne({ _id: run._id as any }),
        ...observations.map((observation) => canonical.findOne({ _id: observation._id as any })),
      ]);
      if (immutableWriteAction(existingRun, run) === "conflict") {
        return NextResponse.json(
          { error: "conflicting regulatory-shadow run replay", id: run._id },
          { status: 409 },
        );
      }
      for (let index = 0; index < observations.length; index++) {
        if (immutableWriteAction(existingObservations[index], observations[index]) === "conflict") {
          return NextResponse.json(
            { error: "conflicting regulatory-shadow observation", id: observations[index]._id },
            { status: 409 },
          );
        }
      }

      let insertedObservations = 0;
      if (!existingRun) {
        await runs.insertOne({ ...run, pushedAt: now } as any);
      }
      for (let index = 0; index < observations.length; index++) {
        if (!existingObservations[index]) {
          await canonical.insertOne({ ...observations[index], pushedAt: now } as any);
          insertedObservations++;
        }
      }

      await db.collection("regulatory_shadow_status").updateOne(
        { _id: "latest" as any },
        {
          $set: {
            _id: "latest",
            schema_version: payload.schema_version,
            run_id: payload.run_id,
            collected_at: payload.collected_at,
            lookback_days: payload.lookback_days,
            universe: payload.universe,
            source_status: payload.source_status,
            cot_count: payload.cot_observations.length,
            schedule_13d_count: payload.schedule_13d_filings.length,
            errors: payload.errors,
            pushedAt: now,
          },
        },
        { upsert: true },
      );
      return NextResponse.json({
        ok: true,
        run_id: payload.run_id,
        run: existingRun ? "replayed" : "inserted",
        observations: observations.length,
        inserted_observations: insertedObservations,
      });
    }

    return NextResponse.json({ error: `unknown ingest type: ${type}` }, { status: 400 });
  } catch (e: any) {
    return NextResponse.json({ error: e?.message }, { status: 500 });
  }
}
