#!/usr/bin/env python3
"""One-shot HSI signal: 7-factor decision → option → execute.

Pipeline:
  1. HSI history → multi-horizon model.predict_for_dte (DTE-aligned)
  2. News fetcher (RSS + VADER) → news sentiment
  3. Technical analysis (10 indicators) → TA overall
  4. Volatility regime (VHSI proxy from chain IVs, IV-spike-aware)
  5. Flow analysis (Put/Call ratio)
  6. Inter-market (DXY, HSCEI, USDCNH, HSIF premium)
  7. Economic calendar event gating (pre/post-event blackout)
  8. Decision engine combines all 7 → final CALL/PUT/HOLD
  9. Time-of-day window gate
 10. Option chain → trade idea → (optionally) execute
 11. Telegram report

Run:
  uv run python scripts/run_signal.py                 # dry-run (default)
  uv run python scripts/run_signal.py --execute       # place paper order
  uv run python scripts/run_signal.py --no-news       # skip news
  uv run python scripts/run_signal.py --no-ta         # skip TA
  uv run python scripts/run_signal.py --no-external   # skip inter-market (yfinance)
  uv run python scripts/run_signal.py --no-telegram   # skip notification
  uv run python scripts/run_signal.py --force         # bypass time-window + event gate
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd

from hsi.client import FutuClient
from hsi.config import load_settings
from hsi.cooldown import cooldown_status, reentry_cooldown_status
from hsi.decision import apply_mirofish_gate, decide
from hsi.economic_calendar import check_event_gate
from hsi.execution import execute_trade, RiskBlock
from hsi.explore import (
    EXPLORE_STRATEGY_ID,
    explore_direction,
    fills_today_times,
    is_direction_allowed,
    load_explore_budget,
    today_decision_probs,
)
from hsi.flow import analyze as flow_analyze
from hsi.futures import analyze_futures
from hsi.intermarket import analyze as intermarket_analyze
from hsi.intraday import session_momentum
from hsi.macro import analyze as macro_analyze, build_macro_features
from hsi.fundamental import analyze as fundamental_analyze
from hsi.journal import (
    get_combine_mode,
    get_combine_smoothing,
    get_last_decision_prob,
    get_strategy_id,
    get_variant,
    hkt_today,
    journal_decision,
    journal_skip,
    SKIP_CONVICTION,
    SKIP_COOLDOWN,
    SKIP_REENTRY_COOLDOWN,
    SKIP_NO_EDGE,
    SKIP_NO_LIQUID,
    SKIP_TIME_WINDOW,
    SKIP_EVENT_BLOCK,
    SKIP_MIROFISH_BLOCK,
    SKIP_EXPIRY_CONC,
    SKIP_MAX_POS,
    SKIP_DAILY_LOSS,
    SKIP_IDEMPOTENCY,
    SKIP_OTHER,
)
from hsi.logging_setup import setup_logging, get_logger
from hsi.model import HSIMultiModel
from hsi.mirofish_gate import MirofishGateResult, evaluate_mirofish_gate
from hsi.regime import model_weight_scale, trailing_model_pairs
from hsi.news import NewsFetcher
from hsi.notify import format_signal_report, send
from hsi.pnl import compute_daily_pnl, compute_cumulative_pnl
from hsi.strategy import build_trade_idea, pick_target_expiries
from hsi.technical import analyze as ta_analyze
from hsi.time_window import (
    evaluate_expiry_safety,
    evaluate_trading_window,
    HKT,
)
from hsi.volatility import analyze as volatility_analyze


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true",
                    help="place real paper orders; default is dry-run (signal only)")
    ap.add_argument("--no-news", action="store_true",
                    help="skip news fetch")
    ap.add_argument("--no-ta", action="store_true",
                    help="skip technical analysis")
    ap.add_argument("--no-telegram", action="store_true",
                    help="skip telegram notification entirely")
    ap.add_argument("--notify-mode", type=str, default="action",
                    choices=["action", "always", "never"],
                    help="telegram filter: action=only actionable events, always=every run, never=off (default: action)")
    ap.add_argument("--no-external", action="store_true",
                    help="skip inter-market fetches (DXY etc via yfinance)")
    ap.add_argument("--force", action="store_true",
                    help="bypass time-of-day window gate AND economic event gate (manual override)")
    ap.add_argument("--retrain", action="store_true",
                    help="force model retraining (all horizons)")
    ap.add_argument("--strategy", type=str, default=None,
                    help="sleeve id (s1_control default; s3_intraday future) — "
                         "overrides settings strategy.strategy_id")
    args = ap.parse_args()

    cfg = load_settings()
    setup_logging(cfg["logging"]["level"], cfg["logging"]["log_file"])
    log = get_logger("signal")
    env = cfg["env"]
    s = cfg["strategy"]
    dec_cfg = cfg.get("decision", {})
    dry_run = not args.execute
    force = args.force
    variant = get_variant(cfg)
    combine_mode = get_combine_mode(cfg)
    smoothing_enabled, smoothing_span = get_combine_smoothing(cfg)
    strategy_id = args.strategy or get_strategy_id(cfg)
    journal_dir = Path("memory/trades")

    # Sleeve configuration overrides (architecture A4)
    sleeve_cfg = (s.get("sleeves", {}) or {}).get(strategy_id, {})
    target_dte_min = int(sleeve_cfg.get("target_dte_min", s.get("target_dte_min", 4)))
    target_dte_max = int(sleeve_cfg.get("target_dte_max", s.get("target_dte_max", 11)))
    call_target_delta = float(sleeve_cfg.get("call_target_delta", s.get("call_target_delta", 0.40)))
    put_target_delta = float(sleeve_cfg.get("put_target_delta", s.get("put_target_delta", -0.40)))
    spread_max_pct = float(sleeve_cfg.get("spread_max_pct", s.get("spread_max_pct", 0.60)))
    conviction_min_conf = float(sleeve_cfg.get("conviction_min_confidence", (s.get("conviction_gate", {}) or {}).get("min_confidence", 0.15)))
    iv_gate_enabled = bool(sleeve_cfg.get("iv_gate_enabled", (s.get("iv_gate", {}) or {}).get("enabled", True)))
    # Sleeve loss-containment cap (s1_control max_qty: 1, 2026-11-20): clamps
    # the sizing budget's contract ceiling for this sleeve only. None = no cap.
    sleeve_max_qty = sleeve_cfg.get("max_qty")
    sleeve_max_contracts = (
        max(1, min(int(s.get("max_contracts_per_trade", 5)), int(sleeve_max_qty)))
        if sleeve_max_qty else int(s.get("max_contracts_per_trade", 5))
    )

    log.info("signal_run_start", env=env["futu_env"], dry_run=dry_run,
             force=force, variant=variant, combine_mode=combine_mode,
             smoothing_enabled=smoothing_enabled, strategy_id=strategy_id,
             target_dte_min=target_dte_min, target_dte_max=target_dte_max)

    # ── 1. Load HSI history ────────────────────────────────────────────
    hsi_path = Path(cfg["data"]["hsi_history_path"])
    if not hsi_path.exists():
        log.error("hsi_history_missing", hint="run scripts/fetch_data.py first")
        return 1
    hsi_df = pd.read_parquet(hsi_path)
    log.info("hsi_loaded", rows=len(hsi_df), last=str(hsi_df["date"].iloc[-1]))

    # ── Depth guard (2026-11-24): refuse to trade blind on a truncated file.
    # ma120/trend_slope_60 need 120 bars; build_features drops NaN so <150 rows
    # yields empty feats -> model 0.5 neutral + ta_insufficient_history. Seen
    # 11-15→11-24: parquet collapsed 2542 -> 45 rows (data/ gitignored, lost on
    # monorepo move), live blend ran 9 days with a dead model. 150 = honest floor.
    if len(hsi_df) < 150:
        log.error("hsi_history_insufficient",
                   rows=len(hsi_df), min_rows=150,
                   hint="run scripts/backfill_history.py --years 10, then fetch_data.py")
        return 3

    # ── Freshness check ────────────────────────────────────────────────
    # Refuse to trade on stale features. HSI history should be updated daily by
    # fetch_data.py; if the latest bar is > 3 calendar days old, the model is
    # using stale inputs. 1-day staleness on a weekday is OK (overnight is normal);
    # 3+ days means the cron is broken or HKEX was closed.
    from datetime import date as _date
    last_date = pd.to_datetime(hsi_df["date"].iloc[-1]).date()
    days_stale = (hkt_today() - last_date).days
    # 2026-11-20: 3 -> 5. Calendar-day counting false-trips on Fri + Mon-holiday
    # weekends (2026-10-19 Chung Yeung: Fri 10-16 bar read as 4d stale on Tue
    # 10-20, aborting a healthy session). 5 still trips a real multi-day feed
    # break within a week; >1d still warns every run. Revisit if HKEX adds
    # longer holiday stretches without a scheduled-fetch exemption.
    MAX_STALE_DAYS = 5
    if days_stale > MAX_STALE_DAYS:
        log.error("hsi_history_stale",
                  last_date=str(last_date), days_stale=days_stale,
                  max_stale_days=MAX_STALE_DAYS,
                  hint="run scripts/fetch_data.py to refresh; aborting signal run")
        return 3
    if days_stale > 1:
        log.warning("hsi_history_slightly_stale",
                    last_date=str(last_date), days_stale=days_stale)
    else:
        log.info("hsi_history_fresh", last_date=str(last_date), days_stale=days_stale)

    # ── 2. Multi-horizon model (DTE-aligned) ────────────────────────────
    model_dir = Path(cfg["data"]["model_path"]).parent
    mm = HSIMultiModel(model_dir)
    metrics = mm.fit_or_load(hsi_df, retrain=args.retrain)

    # Log metrics for each horizon
    for h, m in metrics.items():
        log.info("model_metrics", horizon=h,
                 acc=m.get("val_acc"), auc=m.get("val_auc"),
                 n=m.get("val_n"))

    # Use DTE-matched prediction: pick a representative DTE (midpoint of target range)
    representative_dte = (target_dte_min + target_dte_max) // 2
    model_prob = mm.predict_for_dte(hsi_df, dte=representative_dte)
    all_probs = mm.predict_all(hsi_df)
    log.info("prediction",
             dte_aligned=round(model_prob, 3), dte_used=representative_dte,
             all_probs={str(h): round(v, 3) for h, v in all_probs.items()},
             threshold=s["signal_threshold"])

    # ── 3. News sentiment (RSS + VADER, with finance lexicon boost) ────
    # Actionability gate: the blend weight (0.08) assumes HSI-relevant
    # evidence. With <3 relevant articles the sentiment is noise — pass
    # None so the engine redistributes the weight instead of voting 0.50.
    # news_sig is kept for the Telegram report either way.
    news_sig = None
    news_sentiment = None
    if not args.no_news:
        try:
            news_cfg = cfg.get("news", {})
            nf = NewsFetcher(
                max_age_hours=news_cfg.get("max_age_hours", 36),
                max_articles_per_feed=news_cfg.get("max_articles_per_feed", 10),
            )
            news_sig = nf.fetch()
            if news_sig.is_actionable():
                news_sentiment = news_sig.sentiment
            else:
                log.info(
                    "news_not_actionable",
                    articles=news_sig.article_count,
                    hsi_relevant=news_sig.hsi_relevant_count,
                    reason="<3 HSI-relevant articles; excluding from blend",
                )
            log.info(
                "news_summary",
                articles=news_sig.article_count,
                hsi_relevant=news_sig.hsi_relevant_count,
                sentiment=round(news_sig.sentiment, 3),
                in_blend=news_sentiment is not None,
            )
        except Exception as e:
            log.error("news_fetch_failed", err=str(e))

    # ── 4. Technical analysis ──────────────────────────────────────────
    ta_sig = None
    ta_overall = None
    if not args.no_ta:
        try:
            ta_sig = ta_analyze(hsi_df)
            ta_overall = ta_sig.overall
            log.info(
                "ta_summary",
                direction=ta_sig.direction,
                overall=round(ta_sig.overall, 3),
                rsi=round(ta_sig.rsi, 1),
                adx=round(ta_sig.adx, 1),
            )
        except Exception as e:
            log.error("ta_failed", err=str(e))

    # ── 5. Volatility regime + IV spike detection ──────────────────────
    vol_prob = None
    vol_sig = None
    vol_chain = None
    tgt: list[str] = []
    try:
        client_vol = FutuClient(
            host=env["futu_host"], port=env["futu_port"],
            trade_password=env["futu_trade_pwd"], trd_env=env["futu_env"],
        )
        if client_vol.ping():
            exps = client_vol.hsi_option_expiries()
            tgt = pick_target_expiries(exps, today=hkt_today(),
                                        dte_min=s["target_dte_min"],
                                        dte_max=s["target_dte_max"])
            if tgt:
                vol_chain = client_vol.hsi_option_chain_with_greeks(start=tgt[0], end=tgt[0])
                vol_sig = volatility_analyze(vol_chain)
                # Data-quality gate: when the chain returned no IV/greeks (common
                # on the HSI paper/sim market), the signal's prob_up is a fake
                # 0.5 placeholder. Pass None so the decision engine drops its
                # 0.17 weight instead of blending in noise.
                if vol_sig.data_ok:
                    vol_prob = vol_sig.prob_up
                else:
                    vol_prob = None
                    log.warning("volatility_data_unavailable",
                                reason="chain returned no implied_vol/greeks; "
                                       "excluding signal from decision blend")
                log.info(
                    "volatility_summary",
                    avg_iv=vol_sig.avg_iv, skew=round(vol_sig.iv_skew, 4),
                    iv_pct=vol_sig.iv_percentile, iv_spike=vol_sig.iv_spike,
                    direction=vol_sig.direction,
                    prob_up=round(vol_prob, 3) if vol_prob is not None else None,
                    data_ok=vol_sig.data_ok,
                )
                if vol_sig.iv_spike:
                    log.warning("iv_spike_detected", reason=vol_sig.iv_spike_reason)
        client_vol.close()
    except Exception as e:
        log.error("volatility_failed", err=str(e))

    # ── 5b. Intraday session momentum (5m bars; Gao et al. JFE 2018) ────
    # First-30-min + session-so-far return, normalized by the previous
    # session's range → bounded prob_up [0.30, 0.70]. Adds a live
    # market-driven timing input to a blend that is otherwise daily-bar
    # based. data_ok=False (pre-open, <5 bars, API fail) → excluded.
    intraday_prob = None
    intraday_sig = None
    try:
        client_id = FutuClient(
            host=env["futu_host"], port=env["futu_port"],
            trade_password=env["futu_trade_pwd"], trd_env=env["futu_env"],
        )
        if client_id.ping():
            bars_5m = client_id.hsi_history(days=3, ktype="K_5M")
            intraday_sig = session_momentum(bars_5m)
            if intraday_sig.data_ok:
                intraday_prob = intraday_sig.prob_up
            else:
                log.info("intraday_unavailable",
                         bars=intraday_sig.bars_today,
                         reason="pre-open / insufficient bars")
        client_id.close()
    except Exception as e:
        log.error("intraday_failed", err=str(e))

    # ── 6. Flow analysis ───────────────────────────────────────────────
    flow_prob = None
    flow_sig = None
    try:
        if tgt:
            flow_chain = vol_chain if vol_chain is not None else None
            if flow_chain is None:
                client_flow = FutuClient(
                    host=env["futu_host"], port=env["futu_port"],
                    trade_password=env["futu_trade_pwd"], trd_env=env["futu_env"],
                )
                if client_flow.ping():
                    exps = client_flow.hsi_option_expiries()
                    tgt_flow = pick_target_expiries(exps, today=hkt_today(),
                                                     dte_min=s["target_dte_min"],
                                                     dte_max=s["target_dte_max"])
                    if tgt_flow:
                        flow_chain = client_flow.hsi_option_chain_with_greeks(start=tgt_flow[0], end=tgt_flow[0])
                client_flow.close()
            if flow_chain is not None and not flow_chain.empty:
                flow_sig = flow_analyze(flow_chain)
                # Data-quality gate: when volume+OI are all zero (paper/sim
                # chain often returns no flow), pass None so the decision
                # engine drops the 0.10 weight instead of blending a fake 0.5.
                if flow_sig.data_ok:
                    flow_prob = flow_sig.prob_up
                else:
                    flow_prob = None
                    log.warning("flow_data_unavailable",
                                reason="chain returned no volume/OI; "
                                       "excluding signal from decision blend")
                log.info(
                    "flow_summary",
                    pc_vol=flow_sig.pc_volume_ratio, pc_oi=flow_sig.pc_oi_ratio,
                    direction=flow_sig.direction,
                    prob_up=round(flow_prob, 3) if flow_prob is not None else None,
                    data_ok=flow_sig.data_ok,
                )
    except Exception as e:
        log.error("flow_failed", err=str(e))

    # ── 7. Inter-market ────────────────────────────────────────────────
    intermarket_prob = None
    intermarket_sig = None
    if not args.no_external:
        try:
            client_im = FutuClient(
                host=env["futu_host"], port=env["futu_port"],
                trade_password=env["futu_trade_pwd"], trd_env=env["futu_env"],
            )
            if client_im.ping():
                intermarket_sig = intermarket_analyze(client_im, use_yfinance=True)
                intermarket_prob = intermarket_sig.prob_up
                log.info(
                    "intermarket_summary",
                    dxy=round(intermarket_sig.dxy_change_5d, 4),
                    usdcnh=round(intermarket_sig.usdcnh_change_5d, 4),
                    hsif_prem=intermarket_sig.hsif_premium,
                    direction=intermarket_sig.direction,
                    prob_up=round(intermarket_prob, 3) if intermarket_prob is not None else None,
                )
            client_im.close()
        except Exception as e:
            log.error("intermarket_failed", err=str(e))

    # ── 7b. Macro/bonds factor ────────────────────────────────────────
    macro_prob = None
    macro_df = None
    if not args.no_external:
        try:
            import yfinance as yf
            macro_cache = hsi_path.parent / "macro_history.parquet"
            if macro_cache.exists():
                macro_df = pd.read_parquet(macro_cache)
                # Refresh: append latest data
                for key, ticker in [("tnx","^TNX"),("irx","^IRX"),("vix","^VIX"),
                                    ("dxy","DX-Y.NYB"),("spx","^GSPC"),("hscei","^HSCE")]:
                    if key not in macro_df.columns:
                        continue
                    new = yf.download(ticker, period="5d", progress=False)
                    if isinstance(new.columns, pd.MultiIndex):
                        new.columns = new.columns.get_level_values(0)
                    if len(new) > 0:
                        latest_val = float(new["Close"].iloc[-1])
                        last_date = pd.Timestamp(new.index[-1]).tz_localize(None)
                        if last_date in macro_df.index:
                            macro_df.loc[last_date, key] = latest_val
                        else:
                            macro_df.loc[last_date, key] = latest_val
                macro_df = macro_df.sort_index().ffill().dropna()
                macro_df.to_parquet(macro_cache)
            else:
                tickers = {"tnx":"^TNX","irx":"^IRX","vix":"^VIX",
                           "dxy":"DX-Y.NYB","spx":"^GSPC","hscei":"^HSCE"}
                frames = {}
                for key, ticker in tickers.items():
                    df = yf.download(ticker, period="10y", progress=False)
                    if isinstance(df.columns, pd.MultiIndex):
                        df.columns = df.columns.get_level_values(0)
                    frames[key] = df["Close"].rename(key)
                macro_df = pd.concat(frames.values(), axis=1).ffill().dropna()
                macro_df.index = pd.to_datetime(macro_df.index).tz_localize(None)
                macro_df.index.name = "date"
                macro_df.to_parquet(macro_cache)

            macro_prob, macro_data = macro_analyze(macro_df)
            log.info("macro_summary", **macro_data)
        except Exception as e:
            log.error("macro_failed", err=str(e))

    # ── 7c. Fundamental valuation factor ──────────────────────────────
    fundamental_prob = None
    if not args.no_external:
        try:
            import yfinance as yf
            etf = yf.Ticker("2800.HK")
            etf_hist = etf.history(period="10y")
            if isinstance(etf_hist.index, pd.DatetimeIndex) and etf_hist.index.tz is not None:
                etf_hist.index = etf_hist.index.tz_localize(None)
            if macro_df is not None and len(etf_hist) > 252:
                fundamental_prob, fund_data = fundamental_analyze(etf_hist, macro_df)
                log.info("fundamental_summary", **fund_data)
        except Exception as e:
            log.error("fundamental_failed", err=str(e))

    # ── 7d. Futures overnight gap + basis factor ─────────────────────
    futures_prob = None
    futures_sig = None
    try:
        client_fut = FutuClient(
            host=env["futu_host"], port=env["futu_port"],
            trade_password=env["futu_trade_pwd"], trd_env=env["futu_env"],
        )
        if client_fut.ping():
            futures_sig = analyze_futures(client=client_fut)
        else:
            futures_sig = analyze_futures()
        client_fut.close()

        if futures_sig and futures_sig.data_ok:
            futures_prob = futures_sig.prob_up
            log.info(
                "futures_summary",
                contract=futures_sig.contract,
                gap_pct=round(futures_sig.overnight_gap_pct * 100, 3),
                basis_pts=round(futures_sig.basis_pts, 1),
                basis_z=futures_sig.basis_z,
                session=futures_sig.session,
                prob_up=round(futures_prob, 3),
            )
        else:
            log.info("futures_unavailable", reason="no snapshot or data invalid")
    except Exception as e:
        log.error("futures_failed", err=str(e))

    # ── 8. Economic calendar event gating ──────────────────────────────
    event_gate = check_event_gate()
    event_blocked = event_gate.blocked and (not force)
    event_size_mult = event_gate.size_multiplier if not force else 1.0
    num_upcoming = len(event_gate.upcoming_24h)
    has_critical = any(e.importance.name == "CRITICAL" for e in event_gate.upcoming_24h)
    has_high = any(e.importance.name == "HIGH" for e in event_gate.upcoming_24h)

    log.info("economic_calendar",
             blocked=event_blocked, size_mult=event_size_mult,
             upcoming_24h=num_upcoming, critical=has_critical, high=has_high,
             reason=event_gate.reason)
    if event_blocked:
        log.warning("economic_event_blocked", reason=event_gate.reason)
    elif event_size_mult < 1.0:
        log.warning("economic_event_size_reduced",
                    multiplier=event_size_mult, reason=event_gate.reason)
    if event_gate.next_event:
        log.info("next_event",
                 name=event_gate.next_event.name,
                 at=event_gate.next_event.dt.strftime("%a %H:%M HKT"))

    # ── 9. Decision: combine all 10 signals ────────────────────────────
    weights = dec_cfg.get("weights", {})
    model_cap = dec_cfg.get("model_cap", 0.65)
    # ── 9a. Regime-adaptive model weight (2026-11-14): the HistGB model is
    # regime-unstable (monthly 1d IC −0.27 Sep / −0.17 Oct / +0.79 Nov) while
    # macro is positive at every horizon. Shrink the model weight when its
    # trailing 20-session IC is inverted; never boost. Scaled weight is what
    # gets journaled, so attribution stays honest.
    rf = s.get("regime_filter", {}) or {}
    if rf.get("enabled", True):
        try:
            _px = hsi_df.copy()
            _px["date"] = pd.to_datetime(_px["date"]).dt.date
            _closes = dict(zip(_px["date"], _px["close"] if "close" in _px else _px.iloc[:, 1]))
            _probs, _outs = trailing_model_pairs(
                journal_dir, _closes, window_sessions=int(rf.get("window_sessions", 20)))
            _rs = model_weight_scale(
                _probs, _outs, min_decisions=int(rf.get("min_decisions", 50)),
                floor=float(rf.get("floor", 0.25)))
            if _rs.applied and "model" in weights:
                weights["model"] = weights["model"] * _rs.scale
                log.warning("regime_model_scaled", detail=_rs.detail,
                            model_weight=round(weights["model"], 4))
            else:
                log.info("regime_model_scale", applied=_rs.applied, detail=_rs.detail)
        except Exception as e:
            log.error("regime_filter_failed", err=str(e))
    prev_prob = None
    if smoothing_enabled:
        prev_prob = get_last_decision_prob(journal_dir, strategy_id=strategy_id)

    decision = decide(
        model_prob=model_prob,
        ta_overall=ta_overall,
        vol_prob=vol_prob,
        flow_prob=flow_prob,
        news_sentiment=news_sentiment,
        intermarket_prob=intermarket_prob,
        macro_prob=macro_prob,
        fundamental_prob=fundamental_prob,
        intraday_prob=intraday_prob,
        futures_prob=futures_prob,
        # Economic event gating
        trade_blocked=event_blocked,
        block_reason=event_gate.reason,
        size_multiplier=event_size_mult,
        num_upcoming_events=num_upcoming,
        has_critical_event=has_critical,
        has_high_event=has_high,
        # Config
        weights=weights,
        call_threshold=s["signal_threshold"],
        put_threshold=1 - s["signal_threshold"],
        model_cap=model_cap,
        # Combine & smoothing configuration (v07y)
        combine_mode=combine_mode,
        smoothing_enabled=smoothing_enabled,
        smoothing_span=smoothing_span,
        prev_prob=prev_prob,
    )
    final_prob = decision.final_prob
    direction = decision.direction
    log.info("final_decision", direction=direction, prob=round(final_prob, 3),
             agreement=decision.agreement, trade_blocked=decision.trade_blocked,
             size_mult=decision.size_multiplier)

    # ── 8b. MiroFish rehearsal gate (paper entries only; never an exit input) ──
    # Valid risk_off / high-vol verdicts shrink larger sleeves. With max_qty=1
    # (or the s5 quantity-one path), a sub-contract result blocks the new entry
    # while preserving the model's direction. --force bypass is attributed.
    mg = MirofishGateResult(detail="not evaluated")
    try:
        mg = evaluate_mirofish_gate(
            cfg.get("mirofish_gate"), mode=env["futu_env"], now=datetime.now(HKT), force=force,
        )
        explore_cfg = s.get("explore_fill", {}) or {}
        quantity_one_entry = (
            (direction == "HOLD" and bool(explore_cfg.get("enabled", False)))
            or strategy_id == EXPLORE_STRATEGY_ID
        )
        apply_mirofish_gate(
            decision, mg, max_contracts=sleeve_max_contracts,
            quantity_one_entry=quantity_one_entry,
        )
        if decision.block_reason == "MIROFISH_BLOCK":
            log.warning("mirofish_gate_block", detail=mg.detail,
                        direction=direction, max_contracts=sleeve_max_contracts)
        elif mg.applied:
            log.warning("mirofish_gate_reduce", detail=mg.detail,
                        new_size_mult=round(decision.size_multiplier, 3))
        else:
            log.info("mirofish_gate", applied=mg.applied, bypassed=mg.bypassed,
                     detail=mg.detail)
    except Exception as e:
        decision.mirofish = {
            "status": "error", "factor": 1.0, "applied": False,
            "bypassed": False, "detail": f"gate error: {e}",
        }
        log.error("mirofish_gate_failed", err=str(e))

    # Journal the full 9-signal decision row for this run so the dashboard's
    # Decisions tab can attribute *why* each run resolved the way it did (which
    # signals were pulling toward/away from the band). One row per run.
    _iv_pct = vol_sig.iv_percentile if (vol_sig is not None and vol_sig.data_ok) else None
    journal_decision(journal_dir, variant=variant, strategy_id=strategy_id,
                     decision=decision, iv_percentile=_iv_pct)

    # ── 9b. IV-percentile gate (v07v) ──────────────────────────────────
    # We BUY options in directional sleeves, so expensive premium is a direct
    # cost: entering at extreme IV percentile buys vol that mean-reverts (IV crush).
    # S4 (s4_ivsell) is the VRP premium selling sleeve — it only activates when
    # IV is extreme (iv_pct >= 0.75).
    ivg = s.get("iv_gate", {}) or {}
    iv_gated = False
    iv_gate_detail = ""
    s4_iv_inactive = False
    s4_iv_detail = ""

    if strategy_id == "s4_ivsell":
        # S4 IV-extreme sleeve (VRP): only sells premium when IV is extreme (>= min_iv_pct, default 0.75)
        min_iv_pct = float(sleeve_cfg.get("min_iv_pct", 0.75))
        current_iv_pct = vol_sig.iv_percentile if (vol_sig is not None and vol_sig.data_ok) else 0.0
        if (vol_sig is None or not vol_sig.data_ok or current_iv_pct < min_iv_pct) and not force:
            s4_iv_inactive = True
            s4_iv_detail = f"S4 IV-extreme sleeve inactive: iv_pct={current_iv_pct:.2f} < {min_iv_pct:.2f}"
            log.info("s4_iv_inactive", iv_pct=current_iv_pct, required=min_iv_pct)
    elif iv_gate_enabled and ivg.get("enabled", True) and vol_sig is not None and vol_sig.data_ok:
        blk_pct = float(ivg.get("block_percentile", 0.75))
        red_pct = float(ivg.get("reduce_percentile", 0.60))
        red_factor = float(ivg.get("reduce_factor", 0.60))
        if vol_sig.iv_percentile >= blk_pct and direction in ("CALL", "PUT") and not force:
            iv_gated = True
            iv_gate_detail = (
                f"IV gate: iv_pct={vol_sig.iv_percentile:.2f} ≥ {blk_pct:.2f} "
                f"(avg_iv {vol_sig.avg_iv:.1%}) — premium too expensive to buy"
            )
            log.warning("iv_gate_block",
                        iv_pct=vol_sig.iv_percentile, block_at=blk_pct,
                        avg_iv=vol_sig.avg_iv, direction=direction)
        elif vol_sig.iv_percentile >= red_pct:
            decision.size_multiplier *= red_factor
            log.info("iv_gate_reduce",
                     iv_pct=vol_sig.iv_percentile, reduce_at=red_pct,
                     new_size_mult=round(decision.size_multiplier, 3))

    # ── 9c. Re-entry & consecutive-loss cooldowns ─────────────────────
    eq_cfg = (cfg.get("exit_quality") or s.get("exit_quality") or {})
    eq_enabled = bool(eq_cfg.get("enabled", False))
    reentry_cfg = eq_cfg.get("reentry_cooldown", {}) or {}
    reentry_enabled = eq_enabled and bool(reentry_cfg.get("enabled", True))

    reentry_blocked = False
    reentry_detail = ""
    if reentry_enabled and direction in ("CALL", "PUT") and not force:
        reentry_hours = float(reentry_cfg.get("hours", 4.0))
        reentry_blocked, reentry_detail = reentry_cooldown_status(
            journal_dir, strategy_id, direction,
            hours=reentry_hours,
        )
        if reentry_blocked:
            log.warning("reentry_cooldown_block", strategy_id=strategy_id,
                        direction=direction, detail=reentry_detail)

    # 3 same-direction CLOSED losses within the trailing 5 trading days →
    # block that direction for 48h (journaled skip COOLDOWN). Data-derived
    # from the journal; kills the consecutive-stop-out bleed pattern.
    cooldown_blocked = False
    cooldown_detail = ""
    if direction in ("CALL", "PUT") and not force:
        ccfg = s.get("cooldown", {}) or {}
        cooldown_blocked, cooldown_detail = cooldown_status(
            journal_dir, strategy_id, direction,
            min_losses=int(ccfg.get("min_losses", 3)),
            window_days=int(ccfg.get("window_days", 5)),
            block_hours=int(ccfg.get("block_hours", 48)),
        )
        if cooldown_blocked:
            log.warning("cooldown_block", strategy_id=strategy_id,
                        direction=direction, detail=cooldown_detail)

    # ── 10. Time-of-day window gate ────────────────────────────────────
    now_hkt = datetime.now(HKT)
    tw = evaluate_trading_window(cfg, now=now_hkt)
    log.info("time_window",
             allowed=tw.allowed, in_window=tw.in_window, in_block=tw.in_block,
             in_block_absolute=tw.in_block_absolute,
             reason=tw.reason, current=tw.current_hkt,
             next_window=tw.next_window)
    # --force can override regular blocks (AHT, closing auction) but NOT
    # absolute blocks (pre-open noise, lunch close, weekends). Forcing into
    # those windows has historically led to bad fills.
    if tw.in_block_absolute:
        window_blocked = True
        log.warning("time_window_absolute_block",
                    reason=tw.reason,
                    hint="NON-OVERRIDABLE — even --force cannot punch through")
    else:
        window_blocked = (not tw.allowed) and (not force)
        if window_blocked:
            log.warning("time_window_blocked", reason=tw.reason,
                        next_window=tw.next_window,
                        hint="use --force to bypass (manual override)")

    # ── 11. Open Futu client ───────────────────────────────────────────
    client = FutuClient(
        host=env["futu_host"],
        port=env["futu_port"],
        trade_password=env["futu_trade_pwd"],
        trd_env=env["futu_env"],
    )
    if not client.ping():
        log.error("opend_unreachable")
        return 2
    account = client.account_info()

    # ── 12. Build trade idea ───────────────────────────────────────────
    today = hkt_today()
    all_expiries = client.hsi_option_expiries()
    es_cfg = (s.get("trading_window", {}) or {}).get("expiry_safety", {}) or {}
    min_dte_floor = int(es_cfg.get("min_dte", 2))
    target = pick_target_expiries(
        all_expiries, today=today,
        dte_min=target_dte_min, dte_max=target_dte_max,
        min_dte_floor=min_dte_floor,
        fallback_closest=(strategy_id in ("s2_spread", "s4_ivsell")),
    )
    idea = None
    skip_logged = False  # True once a skip row has been written (avoids double-counting)
    if direction in ("CALL", "PUT") and target and not decision.trade_blocked and not iv_gated and not s4_iv_inactive and not cooldown_blocked and not reentry_blocked:
        chain_df = client.hsi_option_chain_with_greeks(start=target[0], end=target[0])
        if not chain_df.empty:
            # Use the best DTE-matching model prob for the chosen expiry
            expiry_dt = date.fromisoformat(target[0])
            option_dte = (expiry_dt - today).days
            dte_aligned_prob = mm.predict_for_dte(hsi_df, dte=option_dte)
            log.info("dte_aligned_prob", option_dte=option_dte,
                     dte_prob=round(dte_aligned_prob, 3),
                     generic_prob=round(final_prob, 3))

            log.info("chain_loaded", rows=len(chain_df), expiry=target[0],
                     with_delta=chain_df["delta"].notna().sum() if "delta" in chain_df else 0)

            # Build the trade idea with the 7-factor decision's direction.
            # Pass force_direction so the option is selected from the correct
            # delta bucket (CALL-targeted delta for a CALL, PUT-targeted for PUT).
            # The dte_aligned_prob is still used for sizing (higher confidence → larger
            # position). The threshold is also enforced — if dte_aligned_prob is
            # not strong enough, return None and don't trade.
            idea = build_trade_idea(
                prob_up=dte_aligned_prob,
                threshold=s["signal_threshold"],
                chain=chain_df,
                cash_hkd=account.get("cash", 0),
                max_contracts=sleeve_max_contracts,
                max_position_hkd=s["max_position_hkd"],
                call_target_delta=call_target_delta,
                put_target_delta=put_target_delta,
                spread_max_pct=spread_max_pct,
                force_direction=direction,  # use 7-factor decision direction
                confidence=decision.confidence,  # conviction sizing
                conviction_min_frac=s.get("conviction_min_frac", 0.20),
            )
            if idea is not None and idea.direction != direction:
                # Should never happen with force_direction set, but log if it does
                log.warning("direction_mismatch_post_build",
                            idea_dir=idea.direction, expected=direction)

            # ── LEVER E: conviction gate (variant-tagged) ─────────────────
            # Refuse sub-edge entries. The conviction_min_frac sizing floor only
            # shrinks weak trades; this gate refuses them. Journaled as a skip so
            # the opportunity cost (and the P&L they would have produced) is
            # measurable in deep-analysis.
            cg = s.get("conviction_gate", {}) or {}
            if idea is not None and cg.get("enabled", False):
                cg_min = conviction_min_conf
                if decision.confidence < cg_min:
                    journal_skip(
                        journal_dir, variant=variant, strategy_id=strategy_id,
                        combine_mode=combine_mode,
                        smoothing_enabled=smoothing_enabled,
                        smoothing_span=smoothing_span,
                        reason_code=SKIP_CONVICTION,
                        direction=idea.direction, code=idea.code, qty=idea.qty,
                        confidence=decision.confidence, final_prob=final_prob,
                        detail=f"conf {decision.confidence:.3f} < gate {cg_min:.3f}",
                    )
                    log.info("conviction_gate_skip", code=idea.code,
                             confidence=round(decision.confidence, 4), gate=cg_min)
                    idea = None
                    skip_logged = True

            # Apply economic event size reduction
            if idea is not None and decision.size_multiplier < 1.0:
                orig_qty = idea.qty
                idea.qty = max(1, int(idea.qty * decision.size_multiplier))
                idea.est_cost_hkd = idea.est_cost_hkd * (idea.qty / orig_qty) if orig_qty > 0 else 0
                log.info("size_reduced",
                         original_qty=orig_qty, new_qty=idea.qty,
                         multiplier=decision.size_multiplier)

            # Expiry safety check
            if idea is not None:
                expiry_dt = date.fromisoformat(idea.expiry)
                dte = (expiry_dt - today).days
                is_afternoon = now_hkt.hour >= 14
                is_friday = now_hkt.weekday() == 4
                ok, why = evaluate_expiry_safety(
                    cfg, dte=dte, expiry_date=expiry_dt,
                    is_friday=is_friday, is_afternoon=is_afternoon,
                    now=now_hkt,
                )
                log.info("expiry_safety", dte=dte, expiry=idea.expiry,
                         ok=ok, reason=why)
                if not ok:
                    log.warning("expiry_safety_blocked", reason=why)
                    journal_skip(
                        journal_dir, variant=variant, strategy_id=strategy_id,
                        combine_mode=combine_mode,
                        smoothing_enabled=smoothing_enabled,
                        smoothing_span=smoothing_span,
                        reason_code="EXPIRY_SAFETY",
                        direction=idea.direction, code=idea.code, qty=idea.qty,
                        confidence=decision.confidence, final_prob=final_prob,
                        detail=why,
                    )
                    idea = None
                    skip_logged = True

    # ── 12b. Learning-budget explore fill (2026-09-04) ────────────────
    # ~1 evaluable paper trade/day through NO_EDGE stretches. Fires only on
    # HOLD with no fill yet today; bypasses ONLY the edge gates (band via
    # force_direction, conviction by construction). Safety gates (event
    # blackout, window, expiry, risk blocks) all still apply. Fills carry
    # strategy_id s5_explore + qty 1 — S1 attribution stays pure.
    explore_strategy_id = strategy_id  # default: execute as own sleeve
    xfg = (s.get("explore_fill", {}) or {})
    # Watcher override: data/state/explore_budget.json (written by
    # scripts/watch_explore.py) wins over yaml for max_per_day/min_gap_minutes.
    xfg = load_explore_budget(journal_dir, xfg)
    if (idea is None and direction == "HOLD" and not skip_logged
            and xfg.get("enabled", False) and not decision.trade_blocked
            and not window_blocked and not iv_gated and not s4_iv_inactive
            and target and not force):
        try:
            _cut = datetime.strptime(str(xfg.get("only_after_hkt", "14:00")), "%H:%M").time()
        except ValueError:
            _cut = None
        # Learning budget: max_per_day fills (default 1 = legacy behavior),
        # spaced min_gap_minutes apart (default 60) so the extra fills sample
        # different market conditions instead of adjacent 15-min runs.
        _maxpd = max(1, int(xfg.get("max_per_day", 1)))
        _gap = max(0, int(xfg.get("min_gap_minutes", 60)))
        _fills = fills_today_times(journal_dir, today)
        _gap_ok = (
            not _fills
            or (now_hkt - _fills[-1].astimezone(now_hkt.tzinfo)).total_seconds() >= _gap * 60
        )
        if ((_cut is None or now_hkt.time() >= _cut)
                and len(_fills) < _maxpd and _gap_ok):
            xdir = explore_direction(today_decision_probs(journal_dir, today), final_prob)
            # PUT-only gate (2026-10-13): s5 CALL 1W/8L −309 vs PUT +518.
            # Revert: settings explore_fill.allowed_directions: ["PUT", "CALL"].
            if not is_direction_allowed(xdir, xfg.get("allowed_directions")):
                log.info("explore_fill_direction_blocked", direction=xdir,
                         allowed=xfg.get("allowed_directions"))
            else:
                xchain = client.hsi_option_chain_with_greeks(start=target[0], end=target[0])
                if not xchain.empty:
                    xidea = build_trade_idea(
                        prob_up=final_prob,
                        threshold=s["signal_threshold"],
                        chain=xchain,
                        cash_hkd=account.get("cash", 0),
                        max_contracts=s["max_contracts_per_trade"],
                        max_position_hkd=s["max_position_hkd"],
                        call_target_delta=call_target_delta,
                        put_target_delta=put_target_delta,
                        spread_max_pct=spread_max_pct,
                        force_direction=xdir,  # bypass band; conviction bypassed below
                        confidence=decision.confidence,
                        conviction_min_frac=s.get("conviction_min_frac", 0.20),
                    )
                    if xidea is not None:
                        xqty = max(1, int(xfg.get("qty", 1)))
                        xidea.est_cost_hkd = xidea.est_cost_hkd * (xqty / xidea.qty) if xidea.qty else 0
                        xidea.qty = xqty
                        xidea.rationale += f" [explore s5 day_lean={xdir}]"
                        xexp = date.fromisoformat(xidea.expiry)
                        xok, xwhy = evaluate_expiry_safety(
                            cfg, dte=(xexp - today).days, expiry_date=xexp,
                            is_friday=now_hkt.weekday() == 4,
                            is_afternoon=now_hkt.hour >= 14, now=now_hkt,
                        )
                        if xok:
                            idea = xidea
                            explore_strategy_id = str(xfg.get("strategy_id", EXPLORE_STRATEGY_ID))
                            log.info("explore_fill", direction=xdir, code=xidea.code,
                                     qty=xqty, lean_day=True)
                        else:
                            log.info("explore_fill_expiry_blocked", reason=xwhy)

    if idea is None:
        reason_parts = []
        if decision.trade_blocked and decision.block_reason != "MIROFISH_BLOCK":
            reason_parts.append(f"event_blocked: {decision.block_reason}")
        if decision.block_reason == "MIROFISH_BLOCK":
            reason_parts.append("mirofish_blocked: MIROFISH_BLOCK")
        if s4_iv_inactive:
            reason_parts.append(s4_iv_detail)
        if direction == "HOLD":
            reason_parts.append(f"no_edge (prob={final_prob:.3f})")
        log.info("no_trade_signal",
                 prob_up=final_prob, threshold=s["signal_threshold"],
                 direction=direction,
                 reason="; ".join(reason_parts) if reason_parts else "no edge or no liquid option")
        # Attribution: journal exactly one skip for the decline (unless a more
        # specific gate — conviction / expiry-safety — already recorded one).
        if not skip_logged:
            if s4_iv_inactive:
                rc = SKIP_NO_EDGE
                detail = s4_iv_detail
            elif reentry_blocked and cooldown_blocked:
                rc = SKIP_REENTRY_COOLDOWN
                detail = f"{reentry_detail} | streak_cooldown: {cooldown_detail}"
            elif reentry_blocked:
                rc = SKIP_REENTRY_COOLDOWN
                detail = reentry_detail
            elif cooldown_blocked:
                rc = SKIP_COOLDOWN
                detail = cooldown_detail
            elif iv_gated:
                rc = "IV_EXTREME"
                detail = iv_gate_detail
            elif decision.block_reason == "MIROFISH_BLOCK":
                rc = SKIP_MIROFISH_BLOCK
                detail = decision.mirofish.get("detail", "MIROFISH_BLOCK")
            elif decision.trade_blocked:
                rc = SKIP_EVENT_BLOCK
                detail = decision.block_reason
            elif direction == "HOLD":
                rc = SKIP_NO_EDGE
                detail = f"prob={final_prob:.3f} in no-trade band"
            else:
                # Direction was CALL/PUT but no idea materialized: the chain had
                # no liquid option at target delta, or no expiry in the DTE range.
                rc = SKIP_NO_LIQUID
                detail = "no liquid option / no expiry in DTE range"
            journal_skip(
                journal_dir, variant=variant, strategy_id=strategy_id,
                combine_mode=combine_mode,
                smoothing_enabled=smoothing_enabled,
                smoothing_span=smoothing_span,
                reason_code=rc,
                direction=direction, confidence=decision.confidence,
                final_prob=final_prob, detail=detail,
                mirofish=decision.mirofish if rc == SKIP_MIROFISH_BLOCK else None,
            )
            skip_logged = True

    # Time-window block
    if idea is not None and window_blocked:
        log.info("trade_held_for_window", reason=tw.reason, next_window=tw.next_window,
                 signal_direction=idea.direction, signal_code=idea.code)
        journal_skip(
            journal_dir, variant=variant, strategy_id=strategy_id,
            combine_mode=combine_mode,
            smoothing_enabled=smoothing_enabled,
            smoothing_span=smoothing_span,
            reason_code=SKIP_TIME_WINDOW,
            direction=idea.direction, code=idea.code, qty=idea.qty,
            confidence=decision.confidence, final_prob=final_prob,
            detail=tw.reason,
        )
        idea = None

    # ── 13. Execute ────────────────────────────────────────────────────
    result = None
    if idea and not dry_run:
        try:
            result = execute_trade(
                client, idea,
                journal_dir=journal_dir,
                max_open_positions=s["max_open_positions"],
                daily_loss_limit_hkd=s["daily_loss_limit_hkd"],
                dry_run=False,
                variant=variant,
                strategy_id=explore_strategy_id,
                combine_mode=combine_mode,
                smoothing_enabled=smoothing_enabled,
                smoothing_span=smoothing_span,
            )
        except RiskBlock as e:
            # Expected skip (max positions, expiry concentration, daily loss,
            # or idempotency duplicate). Log as info, not error, AND journal a
            # skip row so the gate's frequency is attributable.
            msg = str(e)
            rl = msg.lower()
            if "daily loss" in rl:
                rc = SKIP_DAILY_LOSS
            elif "max open positions" in rl:
                rc = SKIP_MAX_POS
            elif "expiry concentration" in rl:
                rc = SKIP_EXPIRY_CONC
            elif "idempotency" in rl:
                rc = SKIP_IDEMPOTENCY
            else:
                rc = SKIP_OTHER
            journal_skip(
                journal_dir, variant=variant, strategy_id=explore_strategy_id,
                combine_mode=combine_mode,
                smoothing_enabled=smoothing_enabled,
                smoothing_span=smoothing_span,
                reason_code=rc,
                direction=idea.direction, code=idea.code, qty=idea.qty,
                confidence=decision.confidence, final_prob=final_prob,
                detail=msg,
            )
            log.info("execute_skipped", reason=msg, reason_code=rc)
            result = None
        except Exception as e:
            log.error("execute_failed", err=str(e))
    elif idea and dry_run:
        log.info("dry_run_signal_only",
                 direction=idea.direction, code=idea.code, qty=idea.qty,
                 est_cost_hkd=idea.est_cost_hkd)

    # ── 13.5 PnL computation (before client.close — needs live quotes) ──
    daily = compute_daily_pnl(client, journal_dir)
    cumulative = compute_cumulative_pnl(client, journal_dir)

    client.close()

    # ── 14. Telegram ───────────────────────────────────────────────────
    # Smart notification: in "action" mode, only send when something
    # actionable happened — a directional signal (CALL/PUT, even if later
    # gated by conviction/time-window/risk), a trade idea that materialized,
    # or an order that was placed. Routine no-edge HOLDs are silent (they
    # would otherwise spam ~30 messages/day at the 15-min cadence).
    notify_mode = "never" if args.no_telegram else args.notify_mode
    actionable = (
        result is not None               # order was placed
        or idea is not None              # trade idea still alive (will execute or held)
        or direction in ("CALL", "PUT")  # directional signal existed (may have been gated)
    )
    should_notify = (
        notify_mode == "always"
        or (notify_mode == "action" and actionable)
    )
    if should_notify:
        report = format_signal_report(
            final_prob, s["signal_threshold"], idea, account,
            decision=decision, news=news_sig, ta=ta_sig,
            time_window_decision=tw,
            vol_sig=vol_sig, flow_sig=flow_sig, intermarket_sig=intermarket_sig,
            futures_sig=futures_sig,
            event_gate=event_gate, daily_pnl=daily, cumulative_pnl=cumulative,
        )
        if result:
            report += f"\nOrder: {result.get('status')}  id={result.get('order_id')}"
        code, err = send(report)
        log.info("telegram_sent", code=code, err=err[:200],
                 mode=notify_mode, actionable=actionable)
    else:
        log.info("telegram_skipped", mode=notify_mode, actionable=actionable)

    log.info("signal_run_done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
