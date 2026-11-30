---
title: yfinance .news raise → search-API fallback repair
date_modified: 2026-11-19
tags: [fm, news, yfinance, fallback, outage, signal-pipeline]
status: active
related: [signal-calibration-2026-08-21, mirofish-tilt-and-jev-2026-11-07]
---

# News outage repair (2026-11-19)

## Outage

`news_articles` archive went stale 2026-11-02 → 2026-11-19 (17d, 0 new
articles). `news_fetch_status`: 62 `error` / 16 `ok`, all errors
`YFDataException` (`*** YAHOO! FINANCE IS CURRENTLY DOWN! ***`).

Downstream: `get_news_score` returned `source: "error"` → engine abstains on
new entries (`signals/engine.py` news_unavailable path) → daily runs
`partial` with 0 signals (11-17/18/19), `fm_decisions` frozen since 11-02,
`SVC`/debate context blind. Exits stayed live (SPY sell filled 11-19);
positions/equity/risk snapshots unaffected (intraday job healthy).

## Root cause

`signals/news.py::fetch_news_for_ticker` only used the query1 search-API
fallback when `yf.Ticker(t).news` returned `[]`. Since ~Nov-02 Yahoo's
crumb/auth flow fails hard, so `.news` **raises** `YFDataException` instead
— the fallback never ran and every ticker was marked `error`. Price history
(`.history`) was unaffected; only `.news` breaks. Upgrading yfinance
1.4.1 → 1.6.x does NOT help (same raise); the query1 endpoint itself is fine.

## Fix (`signals/news.py`, `tests/test_news_quality.py`)

On `.news` raise, fall through to `_fetch_yahoo_search_news` and only record
`error` + raise `news_provider_unavailable` when the fallback is also empty.
Empty+empty semantics unchanged (status `ok`, 0 articles → `no_news`, no
abstain). Tests: `test_provider_failure_is_not_no_news` now mocks the
fallback (total outage → still `error`); new
`test_yfinance_raise_falls_back_to_search_api`; `test_empty_success…`
mocked hermetic (was hitting live Yahoo).

## Recovery (live-verified 2026-11-19)

- Single-ticker: `ZM` `error` → `ok`, 9 articles scored.
- Batch refill over candidates+held (86 tickers): 606 articles written,
  fetch_status 93 `ok` / 6 `error`.
- 6 remaining errors are names with zero Yahoo coverage on both paths
  (`RSRV`, `SMLR`, `HLX`, `NWSLL`, `DTSTW`, stale `DORM`): delisted/warrant
  tickers, correctly abstaining — not a bug.
- Next daily run (13:00 ET) should return to `completed` with signals if the
  blend fires; journal resumes automatically.

## Not fixed / by design

- MiroFish empty-graph failures (4 of last 6 sessions) are independent:
  `prepare` finds 0 typed entities when `scheduled_events` is empty (quiet
  week) — sidecar extractor issue, fail-safe (tilt reads stale → 0.0).
- `fm_calibration_report` absent: `CALIBRATION_MODE` defaults off, no writer
  in-tree — legacy blend is the configured behavior, not an outage.
