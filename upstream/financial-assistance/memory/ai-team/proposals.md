# Structural proposals (registry §proposals)

## 2026-10-15 — sleeve engine timeout streak (exit 124, 4/4 sessions) — ask / Evidence / Proposed change / Status

**Ask:** Why does the EOD sleeve engine (`run_sleeves`, wrapped in `timeout`) get
killed at ~3 min wall every night, and should its budget/scope change?

**Evidence:**
- `fundmanager-cron.log`: `[eod] Sleeve engine exited 124 (non-fatal)` on
  Oct 12 (16:34:03), Oct 13 (16:34:12), Oct 14 (16:34:26), Oct 15 (16:33:35) —
  4 consecutive sessions, identical signature.
- Oct 15 run `sleeves_daily-82ce69bf7550`: start 16:30:37, killed 16:33:35.
  Log shows per-ticker `yfinance .news empty → search-API fallback` on every
  ticker plus FRED fetch (~6s) plus SMLR delisted-symbol 404s — the run never
  reaches completion; Mongo OPEN rows carry `sleeve=<none>`.
- Sleeve attribution reporting still works (its own logic), so the failure is
  silent-ish: tagging + candidate refresh are the unverified casualties.

**Proposed change:** TBD by deep retro — candidates: raise the timeout budget,
exclude delisted/unresolvable symbols (SMLR) from the universe before the news
fan-out, or split tag-positions vs refresh-candidates into separate steps so a
slow candidate pass can't kill tagging.

- Oct 16 run `sleeves_daily-2ff831d95697`: start 16:30:36, killed 16:33:34 —
  5th consecutive session. Same cost centers (universal `yfinance .news empty →
  search fallback`, FRED CPIAUCSL read-timeout with 7/8 series cached).
- Oct 19 run `sleeves_daily-46ee855e365d`: start 16:30:59, killed 16:33:57 —
  6th consecutive session (no weekend runs). Same signature (per-ticker
  `yfinance .news empty → search-API fallback` + FRED fetch ~17s, macro
  TIGHTENING). `position_sleeve_tags` / `sleeve_candidates` last refreshed
  2026-10-01 — tagging + candidate refresh unverified casualties confirmed.
  Attribution unaffected (separate `sleeves --status` logic, flushed 20:30:20Z).

- Update 2026-11-26 (EOD brief agent): fresh 3-session streak on the same
  signature — `sleeves_daily` runs killed at ~180s on 11-20, 11-25, and
  11-26 (`[eod] Sleeve engine exited 124 (non-fatal)`; no EOD runs on the
  intervening weekend). 11-26 run `sleeves_daily-741062564337`: start
  16:30:46 EST, killed 16:33:44 EST (~178s); log ends mid-universe at MWA
  after FRED fetch (~7s, 8/8 series) + per-ticker `yfinance .news empty →
  search-API fallback` fan-out (RSRV/ESMC `news_provider_unavailable`).
  Completed 11-11…11-19, so the timeout correlates with universe size /
  news-fan-out latency, not a code change. Tagging + candidate-refresh
  casualties stand (`sleeve_candidates` newest still 2026-11-19);
  attribution verified sane tonight ($15,616.36, sums exact). Filed per the
  11-25 EOD brief's "proposal due on 3rd straight failure" commitment.

- Update 2026-11-27 (EOD brief agent): 4th consecutive failure, same
  signature — run `sleeves_daily-5a4f4b05838e`: start 16:31:38 EST, killed
  16:34:33 EST (~175s, exit 124 non-fatal); FRED 8/8 series (~5s), macro
  STAGFLATION (-0.30); log ends mid-universe (IRMD) after per-ticker
  `yfinance .news empty → search-API fallback` fan-out with 4×
  `get_news_score failed: news_provider_unavailable` (BLBD, RSRV, NAGE,
  ESMC). `position_sleeve_tags` newest row still 2026-11-19 (NFG);
  attribution verified sane tonight (Momentum $5,360 + Untagged $3,236 +
  Value $7,077 = $15,673 vs snapshot positions_value $15,673.87).
  Engine/code untouched.

**Status:** open

## 2026-10-26 — ai-team cron `command not found` streak (mt4-daily.sh / mt4-decision.sh / ai-team-common.sh) — ask / Evidence / Proposed change / Status

**Ask:** Why do the mt4 brief/decision cron scripts emit dozens of
`command not found` errors every run, and are any detector lines (e.g.
`mt4-symbol-starvation`) silently skipping checks?

**Evidence:**
- `logs/ai-team-cron.log` (mtime Oct 26 10:04): 73× `command not found` —
  `mt4-daily.sh:55 'published'`, `mt4-daily.sh:64 'mt4-symbol-starvation'`,
  `mt4-decision.sh:60 'SignalTrader' + 'api-strategy-engine'`,
  `ai-team-common.sh:204 'errors'` (+ syntax error near `REPORT ABSENT`).
- Briefs still emit (brief-mt4.json Oct 26 10:07, brief-hsi.json 08:37Z)
  because dashboard prechecks carry the detector load — so the failure is
  silent-ish: the shell-script check layer may be partially non-functional
  while the JSON layer looks green.

**Proposed change:** TBD by deep retro — candidates: quote/guard the failing
expansions, or retire the dead shell-detector lines if dashboard prechecks
are the canonical source.

**Status:** open

## 2026-11-04 — FM news-provider whole-class failure (2 consecutive main runs) — ask / Evidence / Proposed change / Status

**Ask:** `get_news_score` returns `news_provider_unavailable` for every
candidate two days running — is the news leg of the signal engine silently
dead, and should the engine degrade gracefully (fundamentals+technicals only)
instead of funnelling everything to `data_unavailable`?

**Evidence:**
- `run_logs 20261103-180044-0616cb07`: funnel `data_unavailable=24/32`.
- `run_logs 20261104-180107-5b70a49c`: funnel `data_unavailable=25/32`
  (`news_unavailable`=22, `technical_data_unavailable`=2,
  `missing_fundamentals`=1); `algo-trading.log` shows
  `news_provider_unavailable` on all 32 candidates. Contrast 11-02 run
  (`20261102-180048-b28d2f2b`, `data_unavailable=6/32`, 2 BUYs).
- Alpaca SIP bar-fetch failures are chronic daily noise (yfinance fallback
  covers); the news outage is the step-change and has no allowlist fix.

**Proposed change:** TBD by deep retro — candidates: provider health check
with alerting before the signal pass, documented degraded-news mode, or
explicit news-circuit-breaker so the failure is loud instead of funnel-silent.

**Status:** open

Update 2026-11-05: third consecutive run — `run_logs
20261105-180101-7fad42b3`: funnel `data_unavailable=25/32`
(`news_unavailable`=22, identical to 11-04). Outage persists; no allowlist
fix; entry stays open.

## 2026-11-11 — FM sleeve aggregator targets-then-rejects illiquid names (2 consecutive EOD runs) — ask / Evidence / Proposed change / Status

**Ask:** the sleeve aggregator assigns real target weights to names the
technical/liquidity gate rejects in the same run — is the aggregator scoring
on a universe the execution gate would never clear, and should the liquidity
gate run before weight assignment so proposed orders are executable?

**Evidence:**
- EOD 11-10: 5 orders aggregated (G, RSRV, MWA, AVNT, CTAS); RSRV targeted
  ~20% then rejected for low liquidity/no technical data.
- EOD 11-11 (`sleeves_daily-ea927c11df0a` → `aggregator-0c83642ea6c1`):
  40 scored, 5 aggregated — G +1.00 $28,839 (30%), RSRV +1.00 $19,226
  (20%), AVNT +0.46, CTAS +0.39, QDMI +0.31 — then `RSRV rejected — low
  liquidity: weekly_avg_vol=500` / `QDMI rejected — low liquidity:
  weekly_avg_vol=6,321`, both `[sleeve] skipped — no technical data
  (price/ATR)`. DRY-RUN: 0 submitted, 3 dry-run, 2 skipped.
- Pattern: Value-sleeve +1.00 scores on names with no tradeable data; the
  skip is correct, the targeting is the waste.

**Proposed change:** TBD by deep retro — candidates: pre-filter universe on
`weekly_avg_vol` minimum before scoring, or carry the liquidity verdict into
the aggregator so rejected names get weight 0 with reason instead of a
target-then-skip.

**Status:** open
