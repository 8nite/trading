---
title: Live Verify Round 3 — post-install E2E verification (in progress → findings)
date_modified: 2026-08-25
tags: [live-verify, mt4, signal-api, oversight, ea-v310, dead-feed, zombie-active]
status: active
related: [INDEX, mt4-signal-fix-2026-08-21, mt4-social-unknown-position-close-2026-08-24]
---

# Live Verify Round 3 — 2026-08-25 (feature `live-verify`)

Round-3 execution notes. Round-1 (2026-08-21) passed all pre-window checks;
round-2 note (orchestrator) flagged sig_20260825T004502 investigation + the
17:15Z window. This round re-verified round-1 passes from source + live state,
investigated the un-executed signal, and monitored the Mon 13:15-22:45 ET
social window (17:15Z open).

## Gate + headline status at 14:00Z

- **VAL-EA-085 PASS**: `/healthz` `runtime.agents.trader.ea_version = "3.10"`,
  observed (age ~45s), healthy.
- Social-svc lifetime counts: 17 signals — **0 CONSUMED ever** (headline still
  open), 11 EXPIRED, 5 CANCELLED (+1 stale-cancel reason text updated by M2),
  1 ACTIVE (sig_20260825T004502, see below).
- Engine: lifetime 64 CONSUMED / EXPIRED≥36 (capped page). Post-install
  engine signals generated: exactly ONE (sig_20260824T084500 WTI SHORT,
  published 08:49Z Mon, EXPIRED unacked) — because the bar feed died (below),
  not because of an EA regression. No engine CONSUMED post-install yet.

## TOP INVESTIGATION — why sig_20260825T004502 was never taken

**Verdict: the EA never received it. Its HTTP/log stream was dark for the
signal's entire offerability window (published 00:45:05Z, offerable until
~00:50Z under max_age_seconds=300).**

Evidence chain:
1. WARN-filtered queries pierce the /api/v1/logs row cap (low volume): full
   post-install WARN list starts **2026-08-25T04:00:26Z** ("Position sync
   HTTP=503" during the daily compactor blip). Nothing before 04:00Z exists in
   the store — the last pre-gap entries visible anywhere are ~23:55Z Aug 24.
   The EA logs every failed WebRequest at WARN since v3.10; zero WARN entries
   exist in the window ⇒ the EA shipped no logs ⇒ its outbound HTTP path was
   down (terminal-side network loss), not a silent skip.
2. Corroboration: consumer heartbeat (`executor-11646892`) frozen at
   2026-08-24T04:01:26Z — but this is NOT proof of silence: source review of
   `FileStore.UpsertPositions` shows the consumer record only updates when
   balance/equity/version CHANGES (no position syncs since the account is flat
   and empty). Consumer age is "since last account-state change", not "since
   last sync". Do not use it as an liveness signal.
3. Bar feed: real ticks for ALL FIVE tradeable symbols stopped Monday morning
   (BTCUSD 01:06Z, SPX500 03:20Z, WTI 05:29Z, USDINDEX 06:13Z, XAUUSD 07:38Z
   newest real bars; staggered, hours apart) while FX quote-only symbols
   (EURUSD/USDJPY/GBPUSD — added 2026-08-04 as market-watchlist) keep ticking
   with moving prices and fresh synth fills. Terminal connected, 3 symbols
   alive, 5 dead ⇒ broker-side feed loss for those instruments (gold/index/oil
   groups), not an EA bug. healthz ages 97k-120k s; dashboard shows all 5
   STALE; `mt4-stale-symbols` warning fires (VAL-CROSS-026 PASS).
4. Publisher side: Sunday-night cron run (00:45Z) passed all gates using the
   stored (dead-feed) close as entry price and published successfully —
   publishing works; there was simply no live executor listening.
5. Not candidate (b)/(c): dedup/staleness guards and SymbolSelect paths all
   LOG at WARN in v3.10; no such entries exist. The signal was never polled.

Disposition of the signal itself: left ACTIVE per orchestrator instruction
(legitimate store state, expires 2026-08-27T00:45Z). Dashboard renders it
honestly as pending/lots 0.51; poll honors the age clamp (found:false @300s,
found:true @24h clamp) — VAL-CROSS-031 three-way distinction verified LIVE.

## Root cause of the outage class (for the user)

The MT4 terminal lost tick feeds for the five tradeable CFD groups Monday
morning while staying online for FX quotes. Consequences: engine starved (1
signal in 3.7d vs baseline ~16/day), social publisher prices off dead closes,
and any social OPEN published while the feed is dead cannot execute (EA polls
on a timer — it WILL receive fresh signals at 17:15Z even with dead feeds, but
OrderSend will fail without quotes → loud ERROR + recorded-processed, which is
the designed behavior). **Fix requires user action on the MT4 terminal**
(relogin / refresh quotes / check broker symbol subscriptions for
XAUUSD/BTCUSD/USDINDEX/WTI/SPX500). This is the single blocker on all
time-gated assertions (VAL-EA-086/087/092 etc.).

## Re-verified round-1 passes (source review, v3.10 file)

- H1 atomic edit intact: filter removed + ParseSignalObject gate on poll path
  (comment block documents atomicity); defense-in-depth stopLoss<=0 guard in
  ExecuteSignal (LogError + RememberProcessed).
- D4 guards: staleness 300s + drift 0.10% percent-based, named constants,
  LogWarn + RememberProcessed; guards precede OrderSend.
- D9 persistence: GlobalVariableSet("st_dedup_"+id, TimeCurrent()), TTL 72h >
  48h max TTL, capacity 200; LoadDedupFromGV() runs in OnInit BEFORE
  EventSetTimer(1). Survives terminal restart/template reload/re-attach; not
  guaranteed across OS power loss (documented in-source).
- H2: FlushLogs retains buffer on non-2xx (Print + retain); ring bounded at
  100 by BufferLog overwrite.
- H3: MaybeRefreshInstruments uses separate g_instrumentFetchFailed bool +
  positive timestamps; retry-storm arithmetic fixed.
- H6k: AckSignal breaks immediately on 4xx (LogError, no retry sleeps).
- H5: same-direction skip acks with note "same-direction skip".
- D2 config keys: parses max_risk_pct_of_balance / *_interval_sec; old
  spellings absent. Discriminator for delivery: compiled-in g_cfgLots=0.01 vs
  served 0.07 — live "Config loaded. Lots=0.07" line proves server config
  overrides defaults. (MaxRisk coincidentally equals default 1.0 both sides
  today; Poll=5s also equals compiled-in 5s.)
- CLOSE TTL: publisher sends explicit expires_at=now+180s (>3 poll cycles at
  the EA's 60s close-poll cadence).
- Version strings: #property version "3.10" == EA_VERSION "3.10".

## Observability findings

- Post-install WARN inventory (complete, WARN-filter query pierces row cap):
  16 WARN, 0 ERROR, all transport-class (503s during 04:00Z compactor blip,
  EURUSD 5203 ingest/synth failures) — VAL-EA-089 PASS, VAL-EA-091 PASS
  (every failure-class message ships at WARN; none at INFO).
- **Limitation discovered**: GET /api/v1/logs caps at 1000 rows (~2.5h of
  current synth-spam volume ≈ 200 rows/hour from FX synth fills alone);
  INFO-level history beyond that is unretrievable (WARN/ERROR filters still
  pierce). The Aug-24 08:49 engine-expiry window has NO retrievable INFO logs
  ⇒ cannot prove from logs why that signal expired (feed died 05:29Z WTI ⇒
  almost certainly no-ticks OrderSend failure would have logged ERROR — but 0
  ERROR entries exist post-install, and the expiry predates the 04:00Z prune
  boundary... actually the whole Aug-24 day was pruned; absence is not
  provable either way). Flagged as observability gap, not asserted.
- Dashboard detectors live-checked 14:35Z: mt4-stale-symbols (warning, names
  all 5), mt4-signal-execution-gap (warning, "5 signals expired without
  execution (last 7d)" — CLOSE-expiries/CANCELLED-with-reason correctly
  excluded), mt4-wti-bleed, dq-mt4, social-trades-stale (11h), ea-open-price
  (info), spx500-override (info). mt4-ea-silent correctly quiet (agent age
  fresh); mt4-publish-failure correctly quiet (publishes succeed).
- Zombie-ACTIVE three-way (VAL-CROSS-031): poll@300s found:false /
  poll@86400 found:true / status ACTIVE / dashboard outcome PEND — PASS.
- Auth boundaries: /mt4-signals 307→login unauth; /api/mt4 307; /api/health
  public 200; garbage API key on log GET → 401 invalid.

## Environment facts established this round

- Social cron confirmed host-local America/Toronto (EDT): window 13:15-22:45
  local = 17:15-02:45Z. crontab comment claiming UTC is wrong.
- signals-compactor CronJob (04:00Z daily) causes a brief 503 storm (EA
  retries through it; 14 WARN entries at 04:00:26-44Z Aug 25) — expected.
- Log store retention/pruning appears to remove entries older than ~last 1000
  INFO rows; WARN-filtered queries reach back further (oldest surviving WARN
  = 04:00:26Z Aug 25).

## Time-gated assertions pending the window (all blocked on feed recovery)

VAL-EA-086/087 (first social OPEN/CLOSE CONSUMED), 092 (lots != 0.07 ==
suggested_lots), 094 (stale-reject WARN in field), 095 (restart dedup in
field), 097 (expiry always traced), 104 (no pre-install signal fires
post-install), VAL-EA-088/VAL-CROSS-028 (engine ratio — needs feed), VAL-CROSS-001/
002/004 (money paths), VAL-CROSS-012..018 live ripples. Watcher script:
/tmp/lv/watch.sh → /tmp/lv/watch.log (5-min cadence).

## WINDOW WATCH OUTCOME (17:15Z → 00:55Z) — NEW BLOCKER FOUND

1. **Feed recovered ~15:45Z** (user fixed the terminal): all 5 tradeable
   symbols fresh again (stale_syms 5→0 by 16:50Z); FX synth spam unchanged.
   mt4-stale-symbols detector cleared itself — VAL-CROSS-026 ripple verified.
2. **12 window cron runs watched** (17:15…00:15Z): 11 held by entry gates
   (band hysteresis; BTCUSD spike persisted but plateaued in-band, USDINDEX
   spike faded below threshold, WTI svc collapsed toward 0). Traces + state
   pushed every run; ledger self-healed the last orphan at 17:15Z via the
   UNKNOWN_POSITION terminal branch (svc-flip CLOSE → 409 → close-orphan,
   trades 10→11 rows, 0 open). Pipeline healthy end-to-end.
3. **00:15Z run PUBLISHED a fresh OPEN**: sig_20260826T001503_67ad435c6eac,
   WTI SHORT @ 80.4640, SL 80.5493, TP 80.2934, suggested_lots 0.77,
   expires 48h. Ledger row 11 recorded.
4. **DELIVERY WORKS**: EA log INFO at 00:15:53Z "Signal received: WTI
   id=sig_20260826T001503… source=ingest-response" — 44s publish→delivery.
5. **NEW BLOCKING BUG (v3.10 staleness guard, broker-clock skew)**: at
   00:15:53Z the EA WARNed "REJECTED stale signal … age=10850s
   threshold=300s" on a 51-second-old signal. Root cause (arithmetic-proven):
   `ExecuteSignal` computes `TimeCurrent() − signal.signalTime` where
   signalTime is parsed from the UTC `signal_time` string but TimeCurrent()
   is BROKER time = UTC+3 → every fresh signal appears 3h old → rejected +
   RememberProcessed. Every other timestamp in the EA goes through
   BrokerTimeToUTC(); the new guard does not. Fix: compare against a
   UTC-normalized now (TimeGMT() where available, or apply the same
   broker-offset conversion used elsewhere). Until patched + recompiled +
   reinstalled, NO fresh social OR engine signal can execute (engine signals
   carry UTC signal_time too) — VAL-EA-086/087/092, VAL-CROSS-001/002/004/
   015/017 and the engine-ratio gate are all blocked by this one line.
6. Drift-guard counterfactual: WTI drifted 80.464→80.233 (0.29%) by 01:00Z;
   at delivery time drift was likely <0.10% — the skew bug is the provable
   rejector (age fired first in the code path anyway).
7. Observability invariant HELD: the failure was loud (WARN naming id, age,
   threshold) within 44s of publish — exactly the designed loud-failure
   behavior; the bug was diagnosable from /api/v1/logs alone. VAL-EA-089/091
   continue to hold; VAL-EA-094's mechanism (WARN + no position on stale
   classification) demonstrated but contaminated by the misclassification.
8. Engine post-recovery: bars flowing, strategies scanning, ZERO engine
   signals generated 15:45Z→00:55Z (quiet market, no breakouts) — generation
   starvation, not execution failure; ratio gate remains unevaluable until a
   signal exists AND the skew bug is fixed.

DISPOSITION: returned to orchestrator — needs ea-worker one-line fix +
user recompile/reinstall, then re-run of the time-gated list in the next
window (Wed 13:15 local). sig_20260825T004502 left ACTIVE per instruction
(now past its own 24h offerability clamp; expires 2026-08-27T00:45Z).
sig_20260826T001503_67ad435c6eac sits ACTIVE, recorded-processed in the EA's
dedup ring (rejected) — NOTE: after the fix lands, this signal will still be
offerable (48h TTL, 24h poll clamp until ~00:15Z Aug 27) but the EA's dedup
ring holds it for 72h, so it will NOT re-execute; a FRESH signal is needed
for the headline test unless the operator cancels/clears state deliberately.

