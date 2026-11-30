---
date_modified: 2026-06-06
tags: [hsi, futu, paper-trading, options, bugs]
status: complete
---

# HSI Sub-System Build Session (Jun 5-6, 2026)

Built `~/financial-assistance/hsi/` — a separate HSI call/put options prediction + paper trading system using Futu OpenD, end-to-end from scratch. Pipeline now produces **real paper trades** on the OPTION sim account (acc_id 9080221):

```
HSI history (247d) → HistGradientBoosting → prob_up=0.984
  → Option chain + greeks (246 strikes, snapshot-merged)
  → Filter: 0.40-delta + spread≤30% + bid/ask>0
  → Selected: HK.HSI260629C25200000 (delta 0.41, spread 15.5%, 1,110 HKD)
  → place_order() on acc 9080221 → order_id 7975707 SUBMITTED
  → Telegram report sent
```

## Key finding: `FUTU_TRADE_PWD` is NOT needed for paper trading

Per Futu API docs (https://openapi.futunn.com/futu-api-doc/en/trade/unlock.html):

> "When using live trading accounts, you need to unlock trade before calling Place Order interface, **but when using paper trading accounts, you do not need to unlock trade**."

The demo code (`quick/demo.html`) confirms:
```python
trd_ctx = OpenSecTradeContext(host='127.0.0.1', port=11111)
trd_ctx.place_order(price=500.0, qty=100, code="HK.00700",
                    trd_side=TrdSide.BUY, trd_env=TrdEnv.SIMULATE)
# works without unlock_trade
```

Implementation: `client.unlock()` returns early for `TrdEnv.SIMULATE`:
```python
def unlock(self) -> None:
    if self.trd_env == TrdEnv.SIMULATE:
        log.info("trade_unlock_skipped", env="SIMULATE", reason="paper account")
        return
    # ... REAL env requires password
```

## Paper account structure (gotcha!)

The HK paper trading env has **TWO** sim accounts under one Futu user:
| acc_id | sim_acc_type | Use for |
|---|---|---|
| 9080218 | STOCK (CASH) | HK stock paper only — rejects index options with "This simulated account does not support this security type" |
| **9080221** | **OPTION (MARGIN)** | **HSI index options + HK stock options** |

`_ensure_acc_id()` now prefers `sim_acc_type == 'OPTION'` for `TrdEnv.SIMULATE` so HSI options route to the right account. This is why our first trade attempts failed with "simulated account does not support this security type" — wrong account, not a real API issue.

## Bugs found + fixed (10 total)

| # | File | Issue | Fix |
|---|------|-------|-----|
| 1 | `src/hsi/client.py:70-72` | `OpenSecTradeContext(host, port, security_firm)` positional args shifted in futu-api 10.7 — got `(filter_trdmarket, host, port)` so daemon thread crashed on `sock.connect((11111, 'FUTUSECURITIES'))` | Use kwargs: `OpenSecTradeContext(host=..., port=..., security_firm=...)` |
| 2 | `src/hsi/client.py:ping()` | `get_market_state(["HK"])` returns -1 (wrong code format) | Use `get_global_state()` instead |
| 3 | `src/hsi/client.py:130` | `request_history_kline("HK.800000", ktype_map[ktype], start=None, ...)` collision on `start` (both kwarg and positional) | Use `ktype=ktype_map[ktype]` keyword |
| 4 | `src/hsi/market_data.py:25` | `df["time_key"]` reference after column was renamed to `"date"` | Use `df["date"]` |
| 5 | `src/hsi/strategy.py:select_option` | Accepted options with `bid_price=0` or `ask_price=0`; negative spread_pct passed `<=0.30` check, picking deep-OTM junk like C30400 with delta 0.005 | Filter `df[(df["bid_price"] > 0) & (df["ask_price"] > 0)]` first |
| 6 | `src/hsi/strategy.py:build_trade_idea` | `spread_max_pct` default of 0.06 hardcoded in `select_option`, and `build_trade_idea` never took the param | Added `spread_max_pct: float = 0.30` to `build_trade_idea`, wired from `settings.yaml` |
| 7 | `.venv/.../futu/common/network_manager.py:78` | `event.wait()` no timeout — 20s `_connect_sync` timeout never enforced; daemon threads hung indefinitely on dead OpenD | Patched to `event.wait(timeout=timeout)` |
| 8 | `scripts/run_signal.py` | `--dry-run` and `--execute` argparse both `store_true`, default `args.dry_run=False` broke the `elif idea and args.dry_run:` branch — never logged dry_run_signal_only | Replaced with single `--execute` flag; default is now `dry_run = not args.execute` |
| 9 | `src/hsi/features.py:vol_ratio_5_20` | Used `df["volume"]` which is all 0 for HSI (Futu returns 0 for index volume); `0/0 = NaN` poisoned every row | Use `df["turnover"]` (non-zero) for the volume ratio |
| 10 | `src/hsi/client.py:place_limit_order` (×2 instances) | `adjust_price=True` kwarg no longer in futu-api 10.7 (renamed to `adjust_limit`); also `str(data)` returned the full DataFrame as order_id instead of the actual order_id integer | Drop `adjust_price=True` (default 0 is fine); extract `data["order_id"].iloc[0]` |
| 11 | `src/hsi/client.py:_ensure_acc_id` | Picked first SIMULATE account (STOCK=9080218) which doesn't support HSI index options | Filter `sim_acc_type == 'OPTION'` first for SIMULATE env |
| 12 | `src/hsi/client.py:unlock` | Required `FUTU_TRADE_PWD` even for paper trading | Skip unlock for `TrdEnv.SIMULATE` (per Futu docs) |
| 13 | `src/hsi/client.py` | Two `place_limit_order` methods duplicated — second silently overrode first | Removed the duplicate |

## Stack quirks (HSI-specific)

- **HSI `volume` is always 0** from Futu API. Index has no traded volume in the usual sense. Use `turnover` for any volume-proxy feature.
- **HSI options are extremely illiquid** even in paper env. Best spread for 2026-06-29 calls was **13-15%** (delta 0.20-0.40); most 30-50%; many strikes have bid=0 or ask=0 (no quote).
- **6% spread cap is impossible** for HSI paper. 30% is realistic floor.
- **Liquidity pattern**: ATM calls (delta 0.4-0.7) have tighter spreads than OTM. The HK.HSI260629C25200000 (delta 0.41) is the optimal strike for 0.40-delta targeting on Jun 5, 2026.
- **Greeks come from `get_market_snapshot`**, not `get_option_chain`. Chain returns only static metadata (code, strike, expiry, lot_size, suspension). Need to merge.

## futu-api 10.7.6708 quirks

- `is_connected()` does NOT exist; use `get_global_state()` for ping.
- `OpenSecTradeContext.__init__` signature: `(filter_trdmarket=TrdMarket.HK, host='127.0.0.1', port=11111, is_encrypt=None, security_firm=SecurityFirm.NONE, ai_type=0)`. **Always use kwargs** — positional arg order varies across subclasses.
- `request_history_kline` signature: `(code, start=None, end=None, ktype='K_DAY', ...)`. `ktype` is 4th positional but safest to use kwarg.
- `OpenQuoteContext` and `OpenSecTradeContext` are both 127.0.0.1:11111 — share the OpenD gateway, separate connections.
- `place_order` signature: `(price, qty, code, trd_side, order_type='NORMAL', adjust_limit=0, trd_env='REAL', acc_id=0, ...)`. `adjust_price=True` from older versions was **renamed to `adjust_limit`** with default 0 (no adjustment).
- `place_order` returns a DataFrame with `order_id` column — must extract `data["order_id"].iloc[0]`, not `str(data)`.
- Without `force=True` patch in `open_context_base.py:429` (`result.wait(timeout=20)`), disconnected calls hang forever.

## OpenD download URL (works)

`https://softwaredownload.futustatic.com/Futu_OpenD_10.7.6708_Ubuntu18.04.tar.gz` — 447,966,181 bytes. CDN quirk: HEAD doesn't return Content-Length, but `curl -r N-` Range requests work to probe size; 416 only past EOF.

## Pipeline state (as of Jun 6 2026)

- 247 days HSI history saved at `data/raw/hsi_history.parquet`
- 246 options saved at `data/raw/options_chain_2026-06-29.parquet` (incomplete — only static chain, no Greeks)
- Model trained: val_acc=52.6%, val_auc=70.8%, val_logloss=1.51
- Current signal: prob_up=0.984 (very bullish) → CALL HK.HSI260629C25200000, delta 0.41, spread 15.5%
- 5/5 connection tests PASS
- Telegram: working (one-shot dry-run delivers report)
- **Real paper trade placed**: order_id `7975707` on acc 9080221, status SUBMITTED (then CANCELLED_ALL for cleanup)
- 5 paper orders placed during testing: 7975699, 7975701, 7975704, 7975705, 7975707 — all CANCELLED_ALL

## Open items (for future sessions)

- `FUTU_TRADE_PWD` is empty in `.env` — **NOT NEEDED for paper trading**. Only required if user wants to switch `FUTU_ENVIRONMENT=REAL` for live trading.
- OpenD `bPendingAgreeDisclaimer=0` — paper account disclaimer never agreed (requires Futu desktop app); doesn't block quote/trade APIs but worth noting
- `logging_setup.py` only writes to file via stdlib handlers; structlog goes to stdout. `logs/hsi.log` will be mostly empty until that's fixed (not blocking)
- Cron integration: `hsi/scripts/hsi-cron.sh` exists but is unwired; needs entry for HKT 09:35, 12:00, 15:00
- Model is retrained once; `retrain_every_days: 14` setting is in config but no cron path runs train_model.py automatically
- No position monitoring / exit logic yet — once an option is bought, it stays in the account until manually sold. Need to add a position-management script (check mark-to-market P&L, apply stop/take-profit, exit on signal flip)
