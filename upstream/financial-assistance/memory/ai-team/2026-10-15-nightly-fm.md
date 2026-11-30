---
date_modified: 2026-10-15
tags: [ai-team, fund-manager, nightly-brief, behavior-audit]
status: durable
related: ["[[fundmanager-calibration-policy]]", "[[market-learning]]", "[[lessons/2026-10-13-root-env-overrides-app-env]]"]
---

# Fund Manager — Nightly Brief Detail — 2026-10-15

Phase `nightly` (system `fund-manager`). Trading date Thu 2026-10-15 (US session closed
16:00 EDT; brief generated 2026-10-16T00:22Z = 20:22 EDT). Registry `registry.md` read
first (binding); today's FM morning/main/eod briefs + MT4 nightly (`2026-10-15-nightly.md`,
20:06, occupies the unsuffixed name — this FM record uses the `-nightly-fm.md` suffix per
established precedent, e.g. `2026-10-14-nightly-fm.md`) + last night's FM nightly read;
nothing already-applied re-fixed. Note: the task template names `2026-10-15-nightly.md` as
the output path, but that file already holds tonight's MT4 nightly — overwriting it would
destroy a durable record, so this FM brief lives at `2026-10-15-nightly-fm.md` and the JSON
`memory_path` points here.

## 1. Behavior self-audit (expected vs actual, registry §fund-manager nightly)

| Expected | Actual | Verdict |
|---|---|---|
| Full trading day settled cleanly | Equity $96,131.44 (day -$41.52 / -0.04%); 0 orders created; 0 fills correct (CRS/TILE debate-vetoed at main); 17:00–19:00 intraday SYNCs all `0 reconciled/0 broker-only open`, no stop violations | pass |
| EOD snapshot flushed to `risk_snapshots` | EOD row 20:33:37 UTC present (equity $96,131.44, daily_pnl -$41.52, positions_value $17,237.15); `[eod] Writing equity snapshot... Snapshot: equity=$96,131.44` 16:33:35 — **recovered vs yesterday's exit-124 miss** | pass |
| regulatory-shadow 17:35 ran | Ran 17:35:01–17:35:19, COT ok 2/2, local audit inserted — but **collector exit 1, dashboard push HTTP 400** (`schedule13d.first_seen_at must not precede acceptance_at`). **4th consecutive failure day in-window** (10-12/13/14/15 in `regulatory-shadow.log`; 7th counting 10-08/09 per prior nightly) | **fail (warning)** |
| fm-research 18:05 ran | `18:12:02 pipeline done` (collect 18:05:01–18:11:44, evaluate, refresh); Brier 0.2333 vs baseline 0.25 | pass |
| push-stocks 19:00 landed (marketQuotes fresh) | `2026-10-15, 200 stocks, marketQuotes 4/4` ✓ | pass |
| Positions sync (Mongo == Alpaca) | Dry-run 00:21 UTC: 3 tracked OPEN (INGR 77.0 / NFG 62.18 / UTHR 9.0), prices match EOD post-fix values, `missing_at_broker=[]`, `broker_only=[]`, `closed=[]` — EOD's resync `--apply` holds, no re-drift | pass |
| Order lifecycle clean | Orders 58: 48 filled / 9 canceled / 1 expired (all terminal); 0 non-terminal; no `[RECON]` broker-only warning; no `held_for_orders` skip; no idempotency dupes | pass |
| LLM router within cap | Debate path healthy at main (2/2, $0.00 vs $10 cap); zero evening `llm_router` ERRORs in log tail | pass |
| Executions queue: APPROVED-but-unexecuted run if mechanically safe | Both queues readable, count 0. All of today's approved items executor-reported (`needs-agent`, i.e. human-mapped, unactioned by design). Nothing mechanically safe pending | pass (nothing to execute) |
| CB clear | EOD CB read: drawdown 4.36%, VIX 16.5, kill no, action `ok`; black-swan scan clean 16:30:35 | pass |

## 2. What went wrong

1. **regulatory-shadow dashboard push failed again (exit 1, 17:35:19).** Same HTTP 400
   date-order payload bug (`schedule13d.first_seen_at must not precede
   schedule13d.acceptance_at`); COT ok 2/2, local audit intact every day. Yesterday's
   `fm.appr-regshadow-payload-20261014n` was approved + executor-reported (needs-agent,
   unactioned) → filed fresh `fm.appr-regshadow-payload-20261015n` (manual_only) for the
   new occurrence, not a duplicate id.
2. **MiroFish heartbeat stale 4h** (dashboard `fm-mirofish-heartbeat` warning, tonight's
   precheck actions). Stack-watch log: `watch held — skipping` every 5 min through 20:20
   (orphaned flock still held); `fm-mirofish.log` last write 17:01 (16:45 cron run).
   Resolver itself healthy (0 newly resolved tonight, no backlog). Morning's
   `fm.mirofish-lock-2026-10-15` and EOD's `fm.mirofish-check-2026-10-15` both approved +
   reported needs-agent, still unactioned → filed fresh `fm.mirofish-heartbeat-20261015n`
   (manual_only) with new id per precedent.
3. **Sleeve engine exit=124 — 4th consecutive EOD timeout** (10-12 through 10-15; EOD brief
   §2.1). Attribution unaffected (runs before the engine); EOD snapshot decoupled enough
   to flush tonight (see §1). Structural → already in `scripts/ai-team/proposals.md`
   (open, per EOD brief); carried by reference, not re-proposed (only `endorsed` entries
   become approvals per §proposals).
4. **Thesis overlay re-read absent** (EOD brief §2.2, carried): zero thesis lines in cron
   log — either removed from cron or failing silently. No allowlist fix → recorded in
   errors as owner-triage follow-up, no approval proposed (no defined action).
5. **Benign knowns (no action):** Alpaca SIP 403 → yfinance fallback on all holdings scans
   (steady-state); `yfinance .news empty` on every ticker + SMLR-delisted 404s (also breaks
   SEC ticker-directory lookup: `SMLR: not found in SEC ticker directory`);
   ai-team-cron.log cosmetic quoting errors (all briefs still emit); MT4/SPX items in
   shared actions feed are out of FM scope.

## 3. Late-pipeline verification (Thu, all expected Mon–Fri ET)

- **fund-manager:** EOD snapshot FLUSHED (recovered); regulatory-shadow 17:35 ran / push
  failed (see §2.1); fm-research 18:05 ran ok; push-stocks 19:00 landed with marketQuotes
  4/4.
- **mt4 (external):** social-signals healthy through 00:15Z (traces + dashboard state
  pushed every 30min, 0 open social trades); EA consumers FRESH (age 17s, recovered from
  10-14 P1); stuck-pending >24h: none; signal-api serving (per MT4 nightly). MT4 scope,
  noted only.
- **hsi (external):** `brief-hsi.json` emitted today 04:37; push-hsi log tail undated from
  here (last lines all ✓ pushes); no fired-but-unfilled fault flagged in precheck quality
  (`fired signals filled` pass). HSI scope, noted only.

## 4. Day settlement

- Open: INGR 77.0 / NFG 62.18 / UTHR 9.0 (broker-matched 3/3). Cash ~$78.9k (~82%).
- Close equity $96,131.44, day -$41.52 (-0.04%). EOD attribution reconciles to the cent
  (-$397.63 = Mongo sum after EOD resync).
- 0 orders created, 0 fills — correct: CRS/TILE both `blocked_debate` SELL-veto
  (STRONG_DISAGREEMENT, all 5 personas voted), 3rd straight day on the same pair.
- Concentration (dashboard warning, no allowlisted action): INGR 52% / NFG 42% of FM gross.
- Overnight: nothing pending, no RECON warnings; book rides 3 matched positions into Fri.

## 5. Fix attempts

- `fm.executions-check` (safe): **skipped** — approvals + executions queues both readable,
  count 0. Nothing APPROVED-but-unexecuted to run; today's approved items all
  executor-reported needs-agent (human-mapped by design, not mechanically safe).
- `fm.resync-positions` (safe): **applied (read-only dry-run)** 00:21 UTC —
  `missing_at_broker=[]`, `broker_only=[]`, `closed=[]`, prices match EOD post-fix values.
  No drift, so no `--apply` needed (EOD's `--apply` holds). Rollback: n/a (read-only).
- `fm.idempotency-cleanup` (safe): **skipped** — 0 orders created today, no dupes possible.
- `fm.order-lifecycle-watch` (safe): **skipped** — no `[RECON]` warning, no `held_for_orders`
  skip, 0 broker-only opens on every sync today.
- `fm.router-failover` (safe): **skipped** — debate provider healthy, cost $0.00, zero
  evening router ERRORs.
- Sleeve-engine / regshadow re-runs: **skipped** — no allowlisted command;
  → errors + `pending_approvals`. Risky-fix count: **0/3** (budget untouched).

## 6. Pending approvals (this run)

- `fm.appr-regshadow-payload-20261015n` (manual_only, expires 2026-10-17T00:22Z): new —
  clamp/order schedule13d dates or skip offending filing, re-run 17:35 collector, verify
  push ok (4th consecutive in-window failure day of the same HTTP 400 date-order bug).
- `fm.mirofish-heartbeat-20261015n` (manual_only, expires 2026-10-17T00:22Z): new —
  clear orphaned flock on stack-watch lock / repair 5-min heartbeat, verify one clean run
  + fresh heartbeat (stale 4h at nightly; morning + EOD fixes approved but unactioned).

## 7. Quotes (evidence)

- `[2026-10-15 16:33:35 EDT] [eod] Sleeve engine exited 124 (non-fatal)`
- `Snapshot: equity=$96,131.44 daily_pnl=$-41.52`
- `[2026-10-15 17:35:19 EDT] regulatory-shadow: ERROR: collector exited 1`
- `! dashboard push failed; local audit remains available: dashboard HTTP 400:
  {"error":"invalid regulatory-shadow payload: schedule13d.first_seen_at must not
  precede schedule13d.acceptance_at"}`
- `[2026-10-15 18:12:02 EDT] fm-research: pipeline done`
- `{"ok":true,"asOf":"2026-10-15","topStocks":200,"marketQuotes":4} ✓ Stocks pushed`
- `[2026-10-15 20:20:01] watch held — skipping` (heartbeat log, every 5 min all evening)
- `dry-run ... "missing_at_broker": [], "broker_only": [] @ 2026-10-16T00:21:33Z`
