---
date_modified: 2026-07-06
tags: [hsi, options, monitor, notification, telegram, qty0, closing-state, cron, smart-notify, html-escape, execution, daily-loss, idempotency, date-boundary, edt-hkt]
related: [[hsi-july-desync-attribution-2026-07-02]], [[hsi-options-fixes-2026-06-18]], [[hsi-options-fixes-2026-06-15]]
---

# HSI Options Fixes — 2026-07-06

Three fixes shipped after the 2026-07-06 daily review found a stuck-close bug
+ a fully-suppressed notification channel + an HTML-injection latent crash.
All verified with behavioral unit tests. The stuck 22600P will self-reconcile
on the next monitor cycle (Tue 09:00 HKT).

## 🔴 Bug 1 — qty=0 broker row blocks CLOSING→CLOSED promotion (stuck close)

The 22600P ×5 close (order `8072467`, placed 2026-07-06 09:15 HKT pre-open)
**filled at the broker** — the paper account shows qty=0 for the code.
But the journal never promoted the CLOSING row to CLOSED, so `_confirm_closing_positions`
kept re-running every cycle with no effect. Monitor log showed the symptom:

```
monitor_checking n=1 with_entries=3 with_quotes=1
monitor_skip_zero_qty code=HK.HSI260710P22600000
```

**Root cause:** Futu's `position_list_query` keeps returning a qty=0 row for a
code for the rest of the session after a close fills (settling). The function
built `broker_codes` from ALL rows (incl. qty=0), so `code in broker_codes` was
True and the promotion was skipped with the comment "broker still holds."

**Fix** (`position_monitor.py:_confirm_closing_positions`): filter
`broker_positions` to `qty > 0` before building `broker_codes`. A qty=0 row
means the broker has dropped the position — the close filled. Verified:
- qty=0 → `broker_codes=∅` → promotion fires (was blocked)
- qty=5 → `broker_codes={code}` → promotion correctly blocked

**Effect:** next monitor cycle writes status=CLOSED, records realized
(`(41−252)×5 = −1055` points), clears `data/state/HK_HSI260710P22600000.json`.
Daily PnL will then correctly reflect the realized loss instead of 0/0/0.

## 🔴 Bug 2 — signal Telegram notifications fully suppressed (cron `--no-telegram`)

`hsi-cron.sh:128` hardcoded `--no-telegram` on every signal run. Result: the
detailed 7-factor signal report (decision, trade idea, conviction, fill
confirmation) was **never sent** — only the end-of-day PnL report was. The user
got zero visibility into trade decisions, executed orders, or gated signals.

**Fix** (two parts):

1. **`hsi-cron.sh`**: replaced `--no-telegram` with `--notify-mode action`.
2. **`run_signal.py`**: added `--notify-mode {action,always,never}` (default `action`).
   - `action`: only send when something actionable happened —
     `result is not None` (order placed) OR `idea is not None` (trade idea alive)
     OR `direction in ("CALL","PUT")` (directional signal existed, even if gated
     by conviction/time-window/risk). Routine no-edge HOLDs are silent.
   - `always`: every run notifies (for debugging).
   - `never`: off (the old default behavior).
   - `--no-telegram` is kept as a legacy alias for `--notify-mode never`.

Why `action` not `always`: the 15-min cron cadence would produce ~30 messages/day
during trading hours. Action-mode filters to the ~1-5 actionable events/day
(trade placed, conviction-gated signal, time-window hold, risk block).

**Expected message volume:** 0-1 per typical day (most runs are no-edge HOLDs);
2-5 on a directional day. The 2026-07-06 07:15 CONVICTION_LOW skip on
`HK.HSI260710P23400000` (PUT, conf 0.076 < gate 0.15) would have notified under
the new logic — actionable signal suppressed.

## 🟡 Bug 3 — unescaped HTML in news headlines (latent Telegram 400 crash)

`send_telegram.py` uses `parse_mode="HTML"`. `format_signal_report` pasted raw
RSS headline text (`h['title']`) into the message. Any headline containing
literal `&`, `<`, or `>` (common in financial news: "Stocks < 3% on Fed & ...")
would trigger a Telegram HTTP 400 Bad Request and the message would be dropped
silently (signal runs logged `code=400 err=...`, but cron suppressed even that).

**Fix** (`notify.py`): added `_esc()` wrapper (`html.escape(s, quote=False)`)
applied to all dynamic external text:
- News headlines (`h['title']`)
- IV spike reason (`vol_sig.iv_spike_reason`)

Verified: `"Fed cuts rates < 0.5% & markets rally"` →
`"Fed cuts rates &lt; 0.5% &amp; markets rally"` (Telegram-safe).

## Files changed

- `src/hsi/position_monitor.py` — qty>0 filter in `_confirm_closing_positions`.
- `scripts/run_signal.py` — `--notify-mode` flag + actionable-gated telegram send.
- `scripts/hsi-cron.sh` — `--no-telegram` → `--notify-mode action`.
- `src/hsi/notify.py` — `_esc()` helper + applied to headlines + IV spike reason.

## Verification

- `py_compile` clean on all 3 .py files; `bash -n` clean on hsi-cron.sh.
- qty=0 filter: unit-tested with simulated broker DataFrame (old=blocked,
  new=promotes, edge case qty=5 correctly blocks).
- HTML escape: verified `&`/`<`/`>` all correctly entity-encoded.
- `--notify-mode` argparse: verified `action`/`always`/`never` all parse;
  `--no-telegram` still works as legacy alias.

## Round 2 — execution.py + pnl.py (5 more bugs)

Deeper code review after the first round found two bug CLASSES recurring across
the codebase. Both stem from the server running in EDT while trading is in HKT.

### Bug class 1: qty=0 broker rows (same root cause as Bug 1)

Futu's `position_list_query` keeps returning a qty=0 row for the rest of the
session after a close fills. Two more places counted these as "real" positions:

- **Bug A** (`execution.py:_check_max_positions`): `len(positions)` included
  qty=0 rows → a fully-closed position still counted against `max_open_positions=3`.
  After closing 1 of 3 positions, new entries were blocked until the session
  rolled over. **Fix**: filter to `qty > 0` + HSI-options-only before counting.

- **Bug B** (`execution.py:_check_expiry_concentration`): a qty=0 row for a
  just-closed PUT in the same expiry blocked new PUT entries in that expiry
  (`max_per_expiry=1`). **Fix**: filter `qty > 0` before the expiry scan.

### Bug class 2: EDT-vs-HKT date boundary (midnight falls during HKT lunch)

The server runs in EDT. A single HKT trading day spans TWO EDT calendar dates:
- HKT 09:35-11:00 morning = EDT previous-evening (21:35-23:00)
- HKT 14:00-15:30 afternoon = EDT early-morning (02:00-03:30)
- EDT midnight falls during HKT lunch break.

Journal files are named by EDT date. Three places only read ONE file, splitting
a single HKT trading day across two files and breaking cross-boundary logic:

- **Bug C** (`execution.py:_check_daily_loss`): only read today's EDT file. A
  morning-session realized loss didn't count toward the afternoon daily-loss
  check → the `daily_loss_limit_hkd: 5000` could be circumvented (lose 4999
  morning + 4999 afternoon = 9998, ~2× the intended cap). **Fix**: added
  `_trading_day_paths()` helper returning both today's and yesterday's EDT
  files; `_check_daily_loss` now sums across both.

- **Bug D** (`execution.py:_already_submitted_today`): only scanned today's EDT
  file. A code submitted in the morning session (EDT yesterday) wasn't caught
  by the afternoon idempotency check → potential duplicate fill across EDT
  midnight. **Fix**: scan both files via `_trading_day_paths()`.

- **Bug E** (`pnl.py:_load_journal_rows`): daily P&L report only read today's
  EDT file for closes → morning-session closes were missing from the afternoon
  P&L snapshot (signal-run PnL + end-of-day report). **Fix**: read both files
  (today + yesterday).

### Files changed (round 2)

- `src/hsi/execution.py` — `_trading_day_paths()` helper; qty>0 filter in
  `_check_max_positions` + `_check_expiry_concentration`; dual-file scan in
  `_check_daily_loss` + `_already_submitted_today`.
- `src/hsi/pnl.py` — `_load_journal_rows` now reads both EDT-dated files.

### Verification (round 2)

- `py_compile` clean on execution.py + pnl.py.
- `_trading_day_paths`: returns both `trades-{today}.jsonl` and
  `trades-{yesterday}.jsonl`.
- `_check_daily_loss`: morning loss (3000, yesterday file) + afternoon loss
  (2500, today file) = 5500 > 5000 → correctly raises RiskBlock. OLD behavior
  would have seen only 2500 < 5000 (bug confirmed).
- `_already_submitted_today`: finds morning submission in yesterday's file;
  different code correctly NOT found.
- `_check_max_positions`: qty=0 + qty=3 → counts 1 (not 2).
- `_check_expiry_concentration`: qty=0 same-expiry PUT does not block; qty=5
  same-expiry PUT correctly blocks.
- `_load_journal_rows`: finds closes in both yesterday's and today's files.

## Open / deferred

- 22600P reconciliation deferred to next monitor cycle (market closed at fix
  time, 22:56 HKT Mon). Will auto-promote CLOSING→CLOSED on Tue 09:00 HKT.
- No data loss: the broker state (qty=0) is stable overnight; the fix is
  deterministic and will fire exactly once (idempotent journal append).
