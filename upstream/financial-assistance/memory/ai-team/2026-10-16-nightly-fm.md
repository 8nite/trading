---
date_modified: 2026-10-16
tags: [ai-team, fund-manager, nightly-brief, behavior-audit]
status: durable
related: ["[[fundmanager-calibration-policy]]", "[[market-learning]]"]
---

# Fund Manager — Nightly Brief Detail — 2026-10-16

Phase `nightly` (system `fund-manager`). Trading date Fri 2026-10-16 (US session closed
16:00 EDT; brief generated 2026-10-17T00:21Z = 20:21 EDT). Registry `registry.md` read
first (binding); today's FM morning/main/eod briefs (`2026-10-16-morning.md`,
`2026-10-16-main.md`, `2026-10-16-eod.md`), MT4 nightly (`2026-10-16-nightly.md`,
20:05, occupies the unsuffixed name — this FM record uses the `-nightly-fm.md`
suffix per established precedent, e.g. `2026-10-15-nightly-fm.md`), last night's FM
nightly, `memory/ai-team/proposals.md`, and today's `decisions/2026-10-16.md` read;
nothing already-applied re-fixed. Note: the task template names
`2026-10-16-nightly.md` as the output path, but that file already holds tonight's
MT4 nightly — overwriting it would destroy a durable record, so this FM brief lives
at `2026-10-16-nightly-fm.md` and the JSON `memory_path` points here.

Precheck inputs: quality `trusted` (all sources), actions 8 items (1 FM-scoped),
health `overall:down` (sole cause: mt4 `signal-api unreachable /healthz` timeout —
detector artifact per MT4 nightly §2.7, service verified live), approvals readable
count 0, executions readable count 0 (no hidden queue, nothing APPROVED-but-unexecuted).

## 1. Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Expected | Actual | Verdict |
|---|---|---|
| Full trading day settled cleanly | Equity $96,237.02 (day +$71.07 / +0.074%); 0 orders created, 0 fills correct (main-phase vetoes final); 17:00–19:00 intraday SYNCs all `0 reconciled/0 broker-only open`, no stop violations | pass |
| EOD snapshot flushed to `risk_snapshots` | EOD row present (equity $96,237.02, daily_pnl +$71.07, count=533 per EOD brief); `[eod] Writing equity snapshot... Snapshot: equity=$96,237.02` 16:33:34 | pass |
| regulatory-shadow 17:35 ran | Ran 17:35:01–17:35:21, COT ok 2/2, local audit inserted — but **collector exit 1, dashboard push HTTP 400** (`schedule13d.first_seen_at must not precede acceptance_at`). **5th consecutive in-window failure day** (10-12→10-16; 8th counting 10-08/09 per prior-nightly archaeology) | **fail (warning)** |
| fm-research 18:05 ran | `18:10:59 pipeline done` (collect 18:05:01–18:11:44, evaluate, refresh) | pass |
| push-stocks 19:00 landed (marketQuotes fresh) | `2026-10-16, 200 stocks, marketQuotes 4/4` ✓ | pass |
| Positions sync (Mongo == Alpaca) | Dry-run 00:21 UTC: 3 tracked OPEN (INGR 77.0 / NFG 62.18 / UTHR 9.0), prices match EOD post-fix values (97.93/79.92/533.12), `missing_at_broker=[]`, `broker_only=[]`, `closed=[]` — EOD's resync `--apply` holds, no re-drift | pass |
| Order lifecycle clean | Orders 58: 48 filled / 9 canceled / 1 expired (all terminal); 0 non-terminal; no `[RECON]` broker-only warning; no `held_for_orders` skip; no idempotency dupes | pass |
| LLM router within cap | $0.00 today (main-phase 3/3 debate calls ok via opencode/muse-spark), 0 failures; zero evening router ERRORs in log tail | pass |
| Executions queue: APPROVED-but-unexecuted run if mechanically safe | Both queues readable, count 0. Tonight's approved items all executor-reported ok/`needs-agent` (human-mapped, unactioned by design). Nothing mechanically safe pending | pass (nothing to execute) |
| CB clear | EOD CB read: drawdown 4.26%, VIX 20.0, kill no, action `ok`; black-swan scan clean 16:30:32–34 | pass |
| k8s infra (§infra) | trading: dashboard+polymarket Running, restartCount 0, empty lastState; algotrade: signal-api 1/1 Running restartCount 0 (redeploy 04:00:45Z = expected compactor recycle per MT4 nightly); compactors Succeeded | pass |

## 2. What went wrong

1. **regulatory-shadow dashboard push failed again (exit 1, 17:35:21).** Same HTTP 400
   date-order payload bug; COT ok 2/2, local audit intact every day. Last night's
   `fm.appr-regshadow-payload-20261015n` was approved + executor-reported (needs-agent,
   unactioned) and has left the queue → filed fresh `fm.appr-regshadow-payload-20261016n`
   (manual_only) for the new occurrence, not a duplicate id.
2. **MiroFish heartbeat stale 4h** (dashboard `fm-mirofish-heartbeat` warning, tonight's
   precheck actions; `fm-mirofish.log` shows resolver healthy — sim completed, 2 newly
   resolved, 31/31 reconciled 16:58 — the staleness is the status-cron heartbeat, not the
   resolver). This week's lock/heartbeat approvals (10-14/15/16) all executor-reported
   needs-agent, still unactioned → filed fresh `fm.mirofish-heartbeat-20261016n`
   (manual_only) with new id per precedent.
3. **Sleeve engine exit=124 — 5th consecutive EOD timeout** (10-12 through 10-16; run
   `sleeves_daily-2ff831d95697` start 16:30:36, killed 16:33:34). Same cost centers
   (universal `yfinance .news empty → search-API fallback`, FRED CPIAUCSL read-timeout,
   7/8 series cached). Attribution unaffected; snapshot flushed before the kill.
   Structural → open proposal in `proposals.md` (Oct 16 evidence already appended);
   carried by reference, not re-proposed (only `endorsed` entries become approvals).
4. **Thesis overlay re-read absent, 2nd day** (EOD brief §2.2, carried): zero thesis lines
   in cron log. No allowlist fix → recorded in errors as owner-triage follow-up, no
   approval proposed (no defined action).
5. **Health precheck `overall:down` on MT4 signal-api timeout** — detector artifact, not a
   live outage: direct probe `GET /healthz → 200` in-cluster (in-cluster route exists;
   public `/api/v1/health` 404s); MT4 nightly verified ingest→publish→ack→sync all proven
   today (SPX CONSUMED 18:02Z). Out of FM allowlist scope → recorded in errors, no fix.
6. **Benign knowns (no action):** Alpaca SIP 403 → yfinance fallback on all holdings scans
   (steady-state, all three intraday TRAIL scans recovered); `yfinance .news empty` on
   every ticker; SEC EDGAR markdown fetch failed (CRS/TILE/CTAS 10-K/10-Q/8-K);
   ai-team-cron.log cosmetic quoting errors (all briefs still emit); MT4 SPX500 items in
   shared actions feed are MT4-system scope (MT4 nightly owns; SPX rollback still pending
   human review, not re-proposed here).

## 3. Late-pipeline verification (Fri, all expected Mon–Fri ET)

- **fund-manager:** EOD snapshot FLUSHED ($96,237.02 / +$71.07); regulatory-shadow 17:35
  ran / push failed (see §2.1); fm-research 18:05 ran ok (`pipeline done` 18:10:59);
  push-stocks 19:00 landed (`2026-10-16, 200 stocks, marketQuotes 4/4`).
- **mt4 (external):** social-signals healthy through 00:15Z (traces + dashboard state
  pushed every 30min, 0 open social trades); EA consumers FRESH per MT4 nightly (age 25s,
  v3.15, bal 5941.67/eq 5947.40); stuck-pending >24h: 1 DX signal 47h (H1-expiry pattern,
  poll found=false — no allowlisted fix); signal-api serving via vaulted key (detector
  `unreachable` is a dead-route artifact). MT4 scope, noted only.
- **hsi (external):** `brief-hsi.json` emitted 04:36 for 2026-10-16 (`degraded`: 28/28 runs,
  21 HOLD + 7 gated CALLs, flat book, +0 HKD, `fired_unfilled_gated: 7`); push-hsi log tail
  all ✓ pushes (entries undated; last lines 3800 trades / 65 skipped checkpoints). HSI
  scope — HSI nightly owns the gated-fill question, noted only.
- **infra:** approval-executor alive today (runs through 16:45 EDT, all reported ok, zero
  `dashboard unreachable` skips). No new restarts in trading/algotrade (all restartCount 0).

## 4. Day settlement

- Open: INGR 77.0 / NFG 62.18 / UTHR 9.0 (broker-matched 3/3, verified 00:21 UTC). Cash
  ~$78.9k (~82%).
- Close equity $96,237.02, day +$71.07 (+0.074%). Drawdown 4.26% (improved 10bp vs 4.36%
  yesterday). VIX 20.0 vs 16.5 yesterday (elevated, < 30 halt threshold). Port vol 12.2%
  still above 10% target (unchanged).
- 0 orders created, 0 fills — correct: CRS/TILE/CTAS all `blocked_debate` at main
  (5-persona votes, STRONG_DISAGREEMENT on CTAS).
- Attribution reconciles to the cent post-EOD-fix: Value INGR -$483.56; Untagged
  NFG -$30.47 + UTHR +$187.47 = +$157.00; total -$326.56 = Mongo OPEN sum exactly
  (verified again tonight: 97.93/79.92/533.12 unchanged).
- Concentration (dashboard warning, no allowlisted action): INGR 52% / NFG 42% of FM gross
  on dashboard basis (~44%/29%/28% of deployed book). No close trigger → watch only.
- Overnight: nothing pending, no RECON warnings; book rides 3 matched positions into Mon.

## 5. Fix attempts

- `fm.executions-check` (safe): **skipped** — approvals + executions queues both readable,
  count 0. Nothing APPROVED-but-unexecuted to run; week's approved items all
  executor-reported needs-agent (human-mapped by design, not mechanically safe).
- `fm.resync-positions` (safe): **applied (read-only dry-run)** 00:21 UTC —
  `missing_at_broker=[]`, `broker_only=[]`, `closed=[]`, all 3 OPEN prices match EOD
  post-fix values. No drift, so no `--apply` needed (EOD's `--apply` holds). Rollback: n/a
  (read-only, zero state change).
- `fm.idempotency-cleanup` (safe): **skipped** — 0 orders created today, no dupes possible.
- `fm.order-lifecycle-watch` (safe): **skipped** — no `[RECON]` warning, no `held_for_orders`
  skip, 0 broker-only opens on every sync today.
- `fm.router-failover` (safe): **skipped** — debate provider healthy, cost $0.00, zero
  evening router ERRORs.
- Sleeve-engine / regshadow re-runs / thesis: **skipped** — no allowlisted command;
  → errors + `pending_approvals`. Risky-fix count: **0/3** (budget untouched).

## 6. Pending approvals (this run)

- `fm.appr-regshadow-payload-20261016n` (manual_only, expires 2026-10-18T00:21:15Z): new —
  clamp/order schedule13d dates or skip offending filing, re-run 17:35 collector, verify
  push ok (5th consecutive in-window failure day of the same HTTP 400 date-order bug).
- `fm.mirofish-heartbeat-20261016n` (manual_only, expires 2026-10-18T00:21:15Z): new —
  clear orphaned flock on stack-watch lock / repair 5-min heartbeat, verify one clean run
  + fresh heartbeat (stale 4h at nightly; resolver itself healthy).

## 7. Quotes (evidence)

- `[2026-10-16 16:33:34 EDT] [eod] Sleeve engine exited 124 (non-fatal)`
- `Snapshot: equity=$96,237.02 daily_pnl=$+71.07`
- `[2026-10-16 17:35:21 EDT] regulatory-shadow: ERROR: collector exited 1`
- `! dashboard push failed; local audit remains available: dashboard HTTP 400:
  {"error":"invalid regulatory-shadow payload: schedule13d.first_seen_at must not
  precede schedule13d.acceptance_at"}`
- `[2026-10-16 18:10:59 EDT] fm-research: pipeline done`
- `{"ok":true,"asOf":"2026-10-16","topStocks":200,"marketQuotes":4} ✓ Stocks pushed`
- `dry-run ... "missing_at_broker": [], "broker_only": [] @ 2026-10-17T00:21:06Z`
- `[2026-10-16 16:45:06 EDT] reported: fm.mirofish-check-2026-10-16 →
  {"ok":true,…,"executed":true}` (executor alive today)
- `GET /healthz → 200` in-cluster; public `/api/v1/health → 404` (detector artifact)
