---
date_modified: 2026-10-14
tags: [ai-team, fund-manager, nightly-brief, behavior-audit]
status: durable
related: ["[[fundmanager-calibration-policy]]", "[[market-learning]]", "[[lessons/2026-10-13-root-env-overrides-app-env]]"]
---

# Fund Manager — Nightly Brief Detail — 2026-10-14

Phase `nightly` (system `fund-manager`). Trading date Wed 2026-10-14 (US session closed
16:00 EDT; brief generated 2026-10-15T00:21:41Z = 20:21 EDT). Registry `registry.md` read
first (binding); today's FM morning/main/eod briefs + MT4 nightly (`2026-10-14-nightly.md`,
20:02, occupies the unsuffixed name — this FM record uses the `-nightly-fm.md` suffix per
established precedent, e.g. `2026-10-13-nightly-fm.md`) + last night's FM nightly read;
nothing already-applied re-fixed. Note: the task template names `2026-10-14-nightly.md` as
the output path, but that file already holds tonight's MT4 nightly — overwriting it would
destroy a durable record, so this FM brief lives at `2026-10-14-nightly-fm.md` and the JSON
`memory_path` points here.

## 1. Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Expected | Actual | Verdict |
|---|---|---|
| Full trading day settled cleanly | Equity $96,173.05 (day -$278.24 / -0.29%); 0 orders created; 0 fills correct (CRS/TILE debate-vetoed at main); 16:00–19:00 intraday SYNCs all `0 reconciled/0 broker-only open`, no stop violations | pass |
| EOD snapshot flushed to `risk_snapshots` | 6 intraday rows (17:06–23:00 UTC), latest 23:00 UTC equity $96,173.05; **no EOD-type row** — `[eod] Snapshot failed (exit=124, non-fatal)` 16:34:56. 21:00 UTC row also missing (transient Alpaca DNS failure, non-fatal, recovered) | **fail (warning)** — same as EOD finding, unrecovered |
| regulatory-shadow 17:35 ran | Ran 17:35:01–17:35:18, COT ok 2/2, local audit inserted — but **collector exit 1, dashboard push HTTP 400** (`schedule13d.first_seen_at must not precede acceptance_at`). **7th consecutive failure day** (10-08, 10-09, 10-12, 10-13, 10-14 in `regulatory-shadow.log`) | **fail (warning)** |
| fm-research 18:05 ran | `18:11:01 pipeline done`, evidence-brief model_version ok (Brier 0.2345 vs baseline 0.25) | pass |
| push-stocks 19:00 landed (marketQuotes fresh) | `2026-10-14, 200 stocks, marketQuotes 4` ✓ (10-13 had only 3 after `$SPY delisted` hiccup; tonight all 4) | pass |
| Positions sync (Mongo == Alpaca) | Dry-run 00:21 UTC: `missing_at_broker=[]`, `broker_only=[]`, `closed=[]`; 3 OPEN (INGR 77.0 / NFG 62.18 / UTHR 9.0). EOD's NVDA stale-OPEN fix holds — no re-drift | pass |
| Order lifecycle clean | 0 non-terminal orders; no `[RECON]` broker-only warning; no `held_for_orders` skip; no idempotency dupes (0 orders created today) | pass |
| LLM router within cap | Debate path healthy at main (2/2, $0.00 vs $10 cap); zero evening `llm_router` ERRORs in log tail | pass |
| Executions queue: APPROVED-but-unexecuted run if mechanically safe | Both queues readable, count 0. All of today's approved items executor-reported (`needs-agent`, i.e. human-mapped, unactioned by design). Nothing mechanically safe pending | pass (nothing to execute) |
| CB clear | EOD CB read: drawdown 3.95–4.32%, VIX 16.9, kill no, action `ok`; black-swan scan clean 16:31:26 | pass |

## 2. What went wrong

1. **EOD equity snapshot missing (exit=124, 16:34:56).** The snapshot step shares the sleeve
   timeout budget and was killed along with the engine. Latest data is the 19:00 EDT intraday
   snapshot ($96,173.05). Not in the fix allowlist → no autonomous re-run; carried as
   `fm.appr-eod-snapshot-2026-10-14` (manual_only, fresh +24h expiry, MT4-rollback precedent).
2. **Sleeve engine exit=124 — 6th consecutive EOD timeout** (10-07 through 10-14). Attribution
   read unaffected (runs before the engine); refresh never completes at EOD. Structural →
   already in `scripts/ai-team/proposals.md` (open, per EOD brief); folded into the same
   carried approval.
3. **regulatory-shadow dashboard push failed 7th day** (same HTTP 400 date-order payload bug;
   local audit intact every day). Last night's `fm.appr-regshadow-payload-20261013n` was
   approved + executor-reported (needs-agent, unactioned) and expires ~now → filed fresh
   `fm.appr-regshadow-payload-20261014n` (manual_only) for the new occurrence, not a duplicate id.
4. **MiroFish heartbeat stale 4h** (dashboard `fm-mirofish-heartbeat` warning, tonight's
   precheck actions). Resolver itself healthy (27/27 outcomes reconciled, 2 newly resolved
   tonight). Morning's `fm.mirofish-lock-2026-10-14` (orphaned flock) approved + reported
   needs-agent, still unactioned → carried same-id with fresh expiry per precedent.
5. **Transient Alpaca DNS failure 17:00 EDT** (`Failed to resolve paper-api.alpaca.markets`,
   risk-snapshot + account read non-fatal). 18:00/19:00 runs clean. Anomaly only.
6. **Benign knowns (no action):** Alpaca SIP 403 → yfinance fallback on all holdings scans
   (steady-state, 3rd+ day); ai-team-cron.log cosmetic quoting errors (all briefs still emit);
   MT4 P1 outage (terminal/EA silent 9.3h, overall=`down` driver) — out of FM scope, recorded
   for context only, does not drive FM `behavior_status`.

## 3. Late-pipeline verification (Wed, all expected Mon–Fri ET)

- **fund-manager:** EOD snapshot FAILED (see §2.1); regulatory-shadow 17:35 ran / push failed
  (see §2.3); fm-research 18:05 ran ok; push-stocks 19:00 landed with marketQuotes 4/4.
- **mt4 (external):** social-signals healthy through 00:15 (traces + dashboard state pushed,
  0 open social trades); EA consumers NOT fresh (9.3h, terminal-side P1); stuck-pending >24h:
  none flagged; signal-api /healthz reachable, risk_gate ACTIVE (per MT4 nightly).
- **hsi (external):** `brief-hsi.json` emitted today (26 decisions, 16 HOLD / 10 CALL, 0 fills —
  conviction-gated, no execution fault); push-hsi landing unverified from undated log tail;
  no fired-but-unfilled fault. HSI scope, noted only.

## 4. Day settlement

- Open: INGR 77.0 / NFG 62.18 / UTHR 9.0 (broker-matched 3/3). Cash ~$78.9k (~82%).
- Close equity $96,173.05, day -$278.24. NVDA trailing-stop exit realized +$442.22 (+13.37%).
- 0 orders created, 0 fills — correct: CRS/TILE both `blocked_debate` SELL-veto
  (STRONG_DISAGREEMENT, all 5 personas voted). Sleeve attribution reconciles to the cent
  ($17,279 / -$356.11 at EOD read).
- Concentration (dashboard warning, no allowlisted action): INGR 52% / NFG 42% of FM gross.
- Overnight: nothing pending, no RECON warnings; book rides 3 matched positions into PPI Thu 08:30 ET.

## 5. Fix attempts

- `fm.executions-check` (safe): **skipped** — approvals + executions queues both readable,
  count 0. Nothing APPROVED-but-unexecuted to run; today's approved items all
  executor-reported needs-agent (human-mapped by design, not mechanically safe).
- `fm.resync-positions` (safe): **applied (read-only dry-run)** 00:21 UTC —
  `missing_at_broker=[]`, `broker_only=[]`, `closed=[]`. No drift, so no `--apply` needed
  (EOD's `--apply` for NVDA holds). Rollback: n/a (read-only).
- `fm.idempotency-cleanup` (safe): **skipped** — 0 orders created today, no dupes possible.
- `fm.order-lifecycle-watch` (safe): **skipped** — no `[RECON]` warning, no `held_for_orders`
  skip, 0 broker-only opens.
- `fm.router-failover` (safe): **skipped** — debate provider healthy, cost $0.00, zero evening
  router ERRORs.
- Sleeve-engine / snapshot / regshadow re-runs: **skipped** — no allowlisted command;
  → errors + `pending_approvals`. Risky-fix count: **0/3** (budget untouched).

## 6. Pending approvals (this run)

- `fm.appr-eod-snapshot-2026-10-14` (manual_only, expires 2026-10-16T00:21:41Z): carried —
  backfill today's EOD equity/risk snapshot; investigate sleeve-engine exit-124 streak
  (6 straight EODs) incl. raising/splitting its time budget and decoupling the snapshot step.
- `fm.appr-regshadow-payload-20261014n` (manual_only, expires 2026-10-16T00:21:41Z): new —
  clamp/order schedule13d dates or skip offending filing, re-run 17:35 collector, verify push
  ok (7th consecutive failure day of the same HTTP 400 date-order bug).
- `fm.mirofish-lock-2026-10-14` (manual_only, expires 2026-10-16T00:21:41Z): carried —
  clear orphaned flock / repair 5-min heartbeat; precheck still reports stale 4h at nightly.

## 7. Quotes (evidence)

- `[2026-10-14 16:34:26 EDT] [eod] Sleeve engine exited 124 (non-fatal)`
- `[2026-10-14 16:34:56 EDT] [eod] Snapshot failed (exit=124, non-fatal)`
- `[2026-10-14 17:35:18 EDT] regulatory-shadow: ERROR: collector exited 1`
- `! dashboard push failed; local audit remains available: dashboard HTTP 400:
  {"error":"invalid regulatory-shadow payload: schedule13d.first_seen_at must not
  precede schedule13d.acceptance_at"}`
- `[2026-10-14 18:11:01 EDT] fm-research: pipeline done`
- `{"ok":true,"asOf":"2026-10-14","topStocks":200,"marketQuotes":4} ✓ Stocks pushed`
- `dry-run ... "missing_at_broker": [], "broker_only": [], "closed": [] @ 2026-10-15T00:21:10Z`
- `risk_snapshots 10-14 UTC: 6 rows, latest 23:00 equity 96173.05 day_pnl -278.24 (no EOD row)`
