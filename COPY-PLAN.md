# DeepCopy — High-Level Implementation Plan

**Goal:** copy the validated deep-rung strategy from master account 11632704 with our own risk layer. Assumes a **real-time API exposes the master's trade list** (open + closed events). Language target: MQL4 (single EA, any one chart).

Validated performance basis (14 months, statement + hourly-data backtest): copy ≥1.2-lot rungs with own exits → floating DD ~4.7× lower than full mirror, return/DD 7.5–9.1, robust across time/symbols/params.

---

## 1. Architecture (single EA, 6 modules)

```
Real-time API ──► Normalizer ──► Copy Filter ──► Risk Gate ──► Sizer ──► Executor
                                                       │
                                              Position Manager (exits, timers, equity stop)
                                                       │
                                                 Monitor (heartbeat, alerts, stats)
```

| Module | Responsibility |
|---|---|
| Normalizer | Convert API trade records → internal struct; map symbol names (suffix/prefix), dedupe by master ticket |
| Copy Filter | Decide YES/NO on each new master trade (lot threshold, symbol rules, direction) |
| Risk Gate | Enforce exposure limits before any order (one-per-symbol, max concurrent, equity state) |
| Sizer | Compute local lot size from risk rules |
| Executor | Place market orders with broker-side TP/SL; handle requotes/rejects |
| Position Manager | Time-stop, equity stop, optional mirror-close, order bookkeeping |
| Monitor | Master-heartbeat, slippage audit, stats log, alerts (no kill-switch) |

Runs on a 1s timer (`OnTimer`) + every tick for exit management. Poll-based, no DLL needed if the API is reachable via `WebRequest` (REST/JSON); if the API is push-based (socket), use a thin bridge writing to `Common\Files` and read that instead — the rest of the plan is unchanged.

## 2. API data contract (what we need per master trade)

| Field | Type | Notes |
|---|---|---|
| `ticket` | int64 | unique master ticket → dedupe + mapping key |
| `symbol` | string | e.g. "eurjpy"; normalize to broker symbol (`eurjpy.r` etc.) |
| `type` | buy/sell | ignore pending orders |
| `lots` | double | **the core filter field** |
| `openPrice` | double | for slippage audit |
| `openTime` | datetime | skip stale signals older than `MaxSignalAgeSec` |
| `status` | open/closed | closed events only needed if mirror-close mode enabled |
| `heartbeat` | datetime | feed-level liveness |

Internal map: `masterTicket → localTicket` persisted via order comment `DC<ticket>` (survives terminal restart by rescanning open orders).

## 3. Copy decision pipeline (in order — first NO wins)

1. `type` is buy or sell, `status` = open, ticket unseen.
2. Signal age ≤ `MaxSignalAgeSec` (default 30s) — stale entries skip (price has moved).
3. **`lots ≥ MinMasterLots` (default 1.19)** ← the edge filter (deep rungs only).
4. Symbol not blacklisted (optional; default empty — do NOT blacklist usdjpy, 3 trades = noise).
5. Symbol tradeable on our broker (exists, market open, trade allowed).
6. **One-per-symbol: no existing open copy on this symbol** ← biggest DD lever.
7. Total open copies < `MaxConcurrent` (default 8).
8. Account state OK: equity stop not triggered, free margin sufficient.
9. No kill-switch — deep copy never blocks new copies on internal state (see §8, operator directive 2026-10-09).

## 4. Sizing (default: auto pro-rata equity scaling)

| Mode | Formula | When to use |
|---|---|---|
| **1 = Auto Pro-Rata (default)** | `masterLots × (Equity / $1000) × 0.35` | Scales automatically with balance: **0.03 $\rightarrow$ 0.01** and **0.05 $\rightarrow$ 0.02** per $1,000 |
| 0 = Fixed | `FixedLots` (default 0.10) | Fixed lot trading |
| 2 = Risk % | `lots = Equity × RiskPercent / (OwnSLpips × pipVal)` | Sizing strictly by SL pip risk |
| 3 = Direct Master Ratio | `masterLots × MasterRatio` | Direct lot multiplier |

Clamp to broker min/max/lot-step. Sanity cap: never exceed `HardMaxLots` (default 1.0) regardless of formula.

## 5. Exits — our risk layer (the whole point)

On every copied position:

| Exit | Mechanism | Default |
|---|---|---|
| Take profit | broker-side TP on the order | 50 pips |
| Stop loss | broker-side SL on the order | 150 pips |
| Time-stop | timer closes at `OrderOpenTime + MaxHoldHours` | 24h (72h also validated) |
| Equity stop | close ALL copies if aggregate floating ≤ −`EquityStopPct` × equity | 5% |
| Mirror-close (optional) | close copy when master ticket closes | OFF by default (our exits beat mirroring) |

Pips = `Point × 10` on 3/5-digit symbols. TP/SL computed from **our fill price**, not the master's open price.

## 6. State, restart, recovery

- On EA start: rescan open orders with our magic number; rebuild `masterTicket→localTicket` map from comments.
- Any master ticket in our map that has no local order and no API record → log & ignore (never chase).
- Terminal crash mid-copy: worst case is one missed copy or one unmanaged copy; unmanaged copies are caught on restart and get TP/SL re-attached if missing (self-healing pass in OnInit).

## 7. Failure handling

| Event | Behavior |
|---|---|
| API/feed down > `HeartbeatAlertSec` (30s) | alert (Print/push); keep managing existing copies normally (they have broker-side TP/SL) |
| Feed down > `MaxFeedOutageMin` (60m) | alert only — NEVER arm a kill-switch or block new copies (§8, operator directive 2026-10-09); existing copies untouched |
| Order rejected/requoted | retry once with fresh price; else skip + log |
| Partial fill / off-quotes | accept min lot if filled; log slippage |
| Market closed / weekend | skip new copies (master won't trade Fri anyway); exits still enforced |
| Symbol mapping fails | skip + log once per symbol |
| Master behavior drift (rung ≥ 2× previous max lot) | alert + optional pause — pre-committed rule, not discretionary |

## 8. Kill-switch — DISABLED (operator directive 2026-10-09)

No automatic kill-switch. Deep copy NEVER blocks new copies on internal
state — every fault below is alert-only (Print/push), existing copies keep
their broker-side exits, and the next timer may copy again with no manual
resume step:

1. Aggregate copy floating loss ≥ `EquityStopPct` (5%) → closes all copies (§5) but does NOT lock out new copies.
2. Feed silent > 7 days → alert only.
3. Rolling 30-day copy drawdown ≥ 3× backtest p99 (−15% at 1% risk sizing) → alert only.
4. Master ladder visibly changes (see §7) → alert only.

## 9. Parameters (validated defaults)

| Param | Default | Evidence |
|---|---|---|
| MinMasterLots | 1.19 | ≥1.2 rungs = +$21.6k, PF 2.66 (statement-exact) |
| OwnTPpips | 50 | plateau TP30–80 all profitable |
| OwnSLpips | 150 | plateau SL100–200; <150 cuts too many recoveries |
| MaxHoldHours | 24 | best return/DD (9.1); 72h also fine (7.5) |
| OnePerSymbol | true | removing it 2.5×s the DD |
| MaxConcurrent | 8 | rarely binding (Jan-2026 peak was 10) |
| RiskPercent | 1.0 | MC worst streak (15 losses) ≈ −8 to −10% |
| EquityStopPct | 5.0 | above worst simulated episode |
| MaxSignalAgeSec | 30 | entries are extremes, not momentum bursts |
| SizingMode / HardMaxLots | 1 / 1.0 | safety rail |

## 10. Testing & go-live protocol

1. **Unit-ish tests (strategy tester can't poll API):** mock the API with a file of historical master trades → verify filter/sizer/exits reproduce the backtest stats (±slippage).
2. **Demo live 4–8 weeks:** expect 5–10 copies/month, ≥60% WR, per-copy risk ≤1%. Audit entry slippage vs `openPrice` (alert if avg > 3 pips adverse).
3. **Live ramp:** 0.5% risk for first 20 live trades → confirm stats → 1.0%.
4. **Review cadence:** monthly compare copy stats vs this plan's expectations; any ≥2σ deviation → pause + review before continuing.

## 11. Out of scope (v1)

Pending-order masters, partial-position copies, multi-master aggregation, cross-machine push transport (use REST poll or bridge), copying rungs < 1.2 lots (validated as net-negative), equity-curve-based dynamic sizing.

## 12. Reference MT4 implementation (RETIRED 2026-10-24 — relay cutover)

The v1 polling EA (`DeepCopy_REST.mq4`, all client-side policy) is retired:
its four bugs (dead `MinMasterLots` gate under SizingMode 4, 0.01→0.04
oversizing, stale-leg copying with `MaxSignalAgeSec=0`, same-master re-copies
via History-tab-limited `OrdersHistoryTotal`) were proven on the 186-trade
follower/master statement pair (follower −213.44 vs master legs +174.27).

**Canonical now:** thin relay client `~/nodejs/mt4-safe-algo/mt4/DeepCopy_Relay.mq4`
(v2.00, no policy — POSTs state to `/api/relay/sync`, executes commands,
POSTs `/api/relay/result`) + server engine `src/lib/copyEngine.ts` (pure,
tested) + Mongo journal (`relay_copies`, authoritative never-re-copy record)
+ per-follower policy (`relay_configs`, seeded on first sync, `dryRun:true`
until reviewed) + oversight on the server dashboard (`/dashboard` → DeepCopy
Relay, read-only; edits via `PUT /api/relay/config` with the API key).

Legacy notes below describe the retired v1 for forensics only — do not
re-implement client-side policy. The feed contract (`/api/signals`,
`filterAccountId`, envelope, open-only rows) is unchanged.

**API contract (one GET, one array):**
```
GET https://mt4.nexvision.cc/api/signals?accountId=<follower>&accountName=<>&balance=<>&equity=<>&filterAccountId=11632704
X-API-Key: <REDACTED>
→ {"success":true,"code":200,"signals":[
    {"accountId":11632704,"ticket":248828290,"lots":0.01,
     "symbol":"EURAUD","type":"buy","timestamp":"2026-07-22T00:58:44.359Z"}, ...]}
```
- **`filterAccountId` is the master selector** — server returns only that account's signals. Use it via the EA's `MasterAccountID` input. **Do not use `/api/trades`** — that endpoint runs `find({})` with no account filter and no per-row `accountId`, so it mixes every account's trades together (unusable for multi-master).
- `accountId`/`accountName`/`balance`/`equity` identify the **follower** (server-side logging only).
- `ticket` is a JSON **number**; `type` is lowercase **`buy`/`sell`**; only **open** trades are returned (a close = the row vanishes — that's the master-close signal).
- `timestamp` is **UTC ISO-8601** (trailing `Z`) — enables §3.2 signal-age filtering. Compare against `TimeGMT()`, not `TimeCurrent()` (broker server time may not be UTC).
- The server's `&lots=` filter is **exact-match** (±0.0001), not `>=` — useless for the "≥1.19 rungs" rule; keep lot filtering client-side (`MinMasterLots` input).
- Always verify the envelope (`success==true && code==200`) before trusting `signals[]`; on any other response skip the sync and retry next interval.
- Whitelist `https://mt4.nexvision.cc` in *Tools → Options → Expert Advisors → Allow WebRequest for listed URL*.

**Canonical source (retired 2026-10-24):** was `/home/herbert/trading-dashboard/DeepCopy_REST.mq4` (deleted in the relay cutover). Live source of truth is now `~/nodejs/mt4-safe-algo/mt4/DeepCopy_Relay.mq4` — compile that file in MetaEditor — the listing below is a summary; the `.mq4` is the source of truth to avoid drift).

**Key inputs (the ones you set at attach time):**

| Input | Default | Purpose |
|---|---|---|
| `ServerURL` | `https://mt4.nexvision.cc/api/signals` | **Must be `/api/signals`**, not `/api/trades` (see gotcha above) |
| `APIKey` | `<REDACTED>` | prod read-only key |
| `MasterAccountID` | `11632704` | **the master to follow** → sent as `filterAccountId` |
| `MinMasterLots` | `0.03` | §3.3 lower bound: skip starter grid (0.01/0.02) |
| `MaxMasterLots` | `0.05` | §3.3 upper bound: cap risk (skip 1.20+ tail) |
| `MaxSignalAgeSec` | `0` | §3.2 stale-signal filter (0 = off, copies existing open trades on attach) |
| `OnePerSymbol` | `true` | §3.6 — biggest DD lever |
| `OwnTPpips` / `OwnSLpips` | `25` / `100` | §5 broker-side exits matched to median recovery |
| `MaxHoldHours` | `240` | §5 time-stop (10 days = peak recovery profit cutoff) |
| `MirrorMasterClose` | `true` | §5 close copy when master basket resolves |
| `EquityStopPct` | `5.0` | §5/§8.1 — closes all, never locks out new copies |
| `SizingMode` | `1` (risk %) | §4 — `RiskPercent=1.0` |
| `Magic` | `120013` | separates our copies from manual trades |

**Module map (file → plan section):**

```
FetchSignals()    → §1 transport: WebRequest GET /api/signals?filterAccountId=<MasterAccountID>
EnvelopeOK()      → guard: verify {success:true, code:200} before trusting rows
SyncFromJSON()    → §2 normalizer + §3 filter: walk signals[], per-row accountId verify, dispatch TryCopy
TryCopy()         → §3 pipeline (lots/age/blacklist/dedupe/one-per-symbol/concurrent) + §4 sizer + OrderSend
CalcLots()        → §4 sizing (fixed / risk% / master-ratio, clamped to broker min/max/step + HardMaxLots)
ManageCopies()    → §5 exits (equity stop closes but NEVER locks out — no kill-switch per §8) + §8 disabled
OnTimer()         → §7 monitor: heartbeat from local last-success time, outage >60m alerts only, never arms a kill-switch
```

Dedupe & restart-recovery (§6): master ticket → local ticket map lives in the order comment as `DC<masterTicket>`; `FindLocal()` scans open orders by magic + comment, so the map rebuilds itself on EA restart with no persisted state.

**Notes / differences from the CSV variant (`DeepCopy_Receiver.mq4`) and `TradeSyncer.mq4`:**

- Transport: `WebRequest` GET + hand-rolled JSON walk instead of `FileOpen(Common\Files)` CSV — no Sender EA, no shared filesystem, single EA does everything.
- Dedupe: by master ticket via `DC<ticket>` order comment (same scheme as the CSV variant), **not** by symbol/type/lots tuple like `TradeSyncer.mq4` — survives lot-multiplier or suffix changes without phantom re-copies.
- Scope: only opens/closes our own magic-numbered copies (`ManageCopies` never touches trades it didn't open); `TradeSyncer.mq4` closes *any* local trade missing from the server list, which is wrong for a follower account that also trades manually.
- Self-heal on restart: implicit — `FindLocal`/`OpenForSymbol` scan live orders by magic + comment, so the `masterTicket→localTicket` map rebuilds itself in `OnInit` without persisted state (§6).
- Kill-switch (§8) DISABLED by operator directive 2026-10-09: no state arms a lockout or blocks new copies; resume step removed.
