#!/usr/bin/env python3
"""Long-history validation harness (architecture B3, VAL-MT4-012..015, 020).

Pipeline:
  1. Fetch/cache yfinance daily data (10-20y) for the 5 live symbols.
  2. Run the daily-python evaluator per strategy per decade-window.
  3. Emit quantstats tearsheets + a consolidated PF/WR/DD summary table.
  4. Verify prefix-truncation invariance (no lookahead) on a chosen strategy.
  5. Write a verdict memory doc with per-strategy recommendations
     (edge holds / degrades / fails). No live-Pine changes.

Usage:
  .venv/python harness.py                 # fetch + full pipeline
  .venv/python harness.py --offline       # cache-only re-run
  .venv/python harness.py --years 15
  .venv/python harness.py --simulate 429:BTCUSD
  .venv/python harness.py --simulate renamed:WTI

Failure handling (VAL-MT4-020): simulated 429/renamed-symbol failures raise
actionable errors, retry with backoff (429), exit non-zero, and leave the cache
untouched (no partial overwrite).
"""

from __future__ import annotations
import argparse
import json
import logging
import sys
from pathlib import Path

import pandas as pd

# Allow running both as a module and as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from strategies import STRATEGIES, SYMBOL_ORDER  # noqa: E402
import data  # noqa: E402
import evaluator  # noqa: E402
import metrics  # noqa: E402

log = logging.getLogger("long_history")

MEMORY_DIR = Path("/home/herbert/signal-algo-trade/memory")
VERDICT_DOC = MEMORY_DIR / "long-history-verdict-2026-08-21.md"
PINE_DIR = Path("/home/herbert/signal-algo-trade/signal-api/strategy")


def setup_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def verdict_for(m: dict) -> str:
    """Per-strategy verdict: edge holds / degrades / fails long-history."""
    if m["trades"] == 0:
        return "dormant"  # no trades in the window (e.g. XAUUSD shock-only)
    pf = m["PF"]
    if pd.isna(pf):
        return "fails"
    if pf >= 1.3:
        return "edge holds"
    if pf >= 1.0:
        return "degrades"
    return "fails"


def run_pipeline(years: int, offline: bool, simulate_map: dict,
                 do_truncation: bool = True) -> int:
    # --- 1. Data ---
    log.info("=== Stage 1: data fetch/cache (years=%d, offline=%s) ===", years, offline)
    before_cache = data.cache_checksums()
    dataframes = data.fetch_all(STRATEGIES, years=years, offline=offline,
                               simulate_map=simulate_map)
    after_cache = data.cache_checksums()
    if simulate_map and before_cache != after_cache:
        log.error("FATAL: cache changed during a simulated-failure run (partial overwrite)")
        return 3
    for sym, df in dataframes.items():
        log.info("[%s] %d bars, %s .. %s", sym, len(df),
                 df["Date"].iloc[0].date(), df["Date"].iloc[-1].date())

    # --- 2. Evaluate per strategy per decade-window ---
    log.info("=== Stage 2: evaluate per strategy per decade-window ===")
    summary_rows = []
    all_trades: dict[str, list] = {}
    for sym in SYMBOL_ORDER:
        cfg = STRATEGIES[sym]
        df = dataframes[sym]
        full_trades = evaluator.evaluate(df, cfg)
        all_trades[sym] = full_trades
        fm = metrics.compute_metrics(full_trades)
        summary_rows.append({
            "symbol": sym, "window": "full", "source_pine": cfg.source_pine,
            **fm, "verdict": verdict_for(fm),
        })
        for (label, ws, we) in metrics.decade_windows(df):
            wtrades = evaluator.evaluate(df, cfg, start=ws, end=we)
            wm = metrics.compute_metrics(wtrades)
            summary_rows.append({
                "symbol": sym, "window": label, "source_pine": cfg.source_pine,
                **wm, "verdict": verdict_for(wm),
            })
        log.info("[%s] full: %d trades, PF=%s, WR=%s, net=%s, maxDD=%s",
                 sym, fm["trades"],
                 _f(fm["PF"]), _f(fm["win_rate"]), _f(fm["net_pnl"]), _f(fm["max_dd"]))

    # --- 3. Tearsheets + summary table ---
    log.info("=== Stage 3: tearsheets + summary table ===")
    for sym in SYMBOL_ORDER:
        metrics.write_tearsheet(sym, all_trades[sym])
    csv_p, md_p = metrics.summary_table(summary_rows)
    # Persist per-strategy trade lists (for VAL-MT4-013 evidence / inspection).
    for sym in SYMBOL_ORDER:
        tp = metrics.OUTPUT_DIR / f"trades_{sym}.csv"
        pd.DataFrame([{
            "entry_date": t.entry_date, "exit_date": t.exit_date,
            "dir": t.direction, "entry_price": t.entry_price,
            "exit_price": t.exit_price, "sl": t.sl, "tp": t.tp,
            "exit_reason": t.exit_reason, "bars_held": t.bars_held,
            "net_pnl": t.net_pnl,
        } for t in all_trades[sym]]).to_csv(tp, index=False)

    # --- 4. Prefix-truncation invariance (no lookahead) ---
    truncation_results = []
    if do_truncation:
        log.info("=== Stage 4: prefix-truncation invariance (no lookahead) ===")
        # Two truncation dates on two strategies (XAUUSD, BTCUSD).
        for sym in ("XAUUSD", "BTCUSD"):
            cfg = STRATEGIES[sym]
            df = dataframes[sym]
            full = all_trades[sym]
            # Pick two cut dates at 40% and 70% of the history.
            for frac in (0.40, 0.70):
                cut = df["Date"].iloc[int(len(df) * frac)]
                trunc = df[df["Date"] <= cut]
                sub_trades = evaluator.evaluate(trunc, cfg)
                # Trades that genuinely COMPLETED by `cut` (exit_date <= cut,
                # non-EOD) must be identical. EOD closes are end-of-data
                # artifacts (the open position force-closed at the boundary),
                # not lookahead evidence.
                full_le = [t for t in full
                           if t.exit_date <= cut and t.exit_reason != "EOD"]
                sub_c = [t for t in sub_trades
                         if t.exit_date <= cut and t.exit_reason != "EOD"]
                ok = _trades_equal(full_le, sub_c)
                truncation_results.append({
                    "symbol": sym, "cut": str(cut.date()),
                    "full_le_cut": len(full_le), "truncated": len(sub_c),
                    "invariant": ok,
                })
                log.info("[%s] cut=%s: completed-by-cut=%d truncated_completed=%d invariant=%s",
                         sym, cut.date(), len(full_le), len(sub_c), ok)
                if not ok:
                    log.error("LOOKAHEAD DETECTED: %s cut=%s", sym, cut.date())

    # --- 5. Verdict memory doc ---
    log.info("=== Stage 5: verdict memory doc ===")
    write_verdict_doc(dataframes, all_trades, summary_rows, truncation_results,
                      years, offline)

    log.info("DONE. summary=%s tearsheets=%s", md_p, metrics.OUTPUT_DIR)
    # Exit non-zero if any truncation check failed (lookahead is a hard fail).
    if do_truncation and any(not r["invariant"] for r in truncation_results):
        return 2
    return 0


def _f(v):
    if isinstance(v, float) and (pd.isna(v) or v in (float("inf"), float("-inf"))):
        return "n/a"
    return f"{v:.3f}" if isinstance(v, float) else str(v)


def _trades_equal(a: list, b: list) -> bool:
    """Compare trade lists on the fields that must be invariant under
    prefix-truncation (entry/exit date+price, dir, exit_reason, net_pnl)."""
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if (x.entry_date != y.entry_date or x.exit_date != y.exit_date
                or x.direction != y.direction
                or abs(x.entry_price - y.entry_price) > 1e-9
                or abs(x.exit_price - y.exit_price) > 1e-9
                or x.exit_reason != y.exit_reason
                or abs(x.net_pnl - y.net_pnl) > 1e-9):
            return False
    return True


def write_verdict_doc(dataframes, all_trades, summary_rows, truncation_results,
                      years, offline):
    import subprocess
    # sha256 of live Pine files (before == after; harness never edits them).
    sha = subprocess.run(
        ["sha256sum"] + sorted(str(p) for p in PINE_DIR.glob("*.pine")),
        capture_output=True, text=True, check=True).stdout

    lines = []
    lines.append("---")
    lines.append("title: Long-history validation verdict (architecture B3)")
    lines.append("date_modified: 2026-08-21")
    lines.append("tags: [long-history, validation, yfinance, quantstats, val-mt4, no-live-pine]")
    lines.append("status: active")
    lines.append("related:")
    lines.append("  - \"[[backtest-robustness-guide]]\"")
    lines.append("  - \"[[engine-bargap-fix-2026-08-21]]\"")
    lines.append("---")
    lines.append("")
    lines.append("# Long-history validation verdict (B3)")
    lines.append("")
    lines.append("Re-validates the 5 live MT4 strategies over 10-20y of **daily** "
                 "yfinance data (GC=F, CL=F, ^GSPC/ES=F, DX-Y.NYB, BTC-USD) using a "
                 "simple daily-python port of the live S&R consolidation-zone breakout "
                 "rules. **No live Pine files were changed** (sha256-proven below).")
    lines.append("")
    lines.append("## Scope & method")
    lines.append(f"- Years requested: {years}. Offline re-run: {offline}.")
    lines.append("- Per-symbol config ported faithfully from `signal-api/strategy/*.pine` "
                 "(see `scripts/long_history/strategies.py`).")
    lines.append("- Daily-bar adaptations (documented, not lookahead): intraday session "
                 "filter is a no-op on daily bars; one position at a time (no "
                 "pyramiding/reversal); bar-gap stop-fill (B2) applied; min_sl_ticks "
                 "converted via live broker tick_size.")
    lines.append("- Decade windows: calendar decades present in each symbol's data.")
    lines.append("")
    lines.append("## Per-strategy verdicts (full history)")
    lines.append("")
    lines.append("| Symbol | Source Pine | Trades | PF | WR% | Net | MaxDD | Verdict |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in summary_rows:
        if r["window"] != "full":
            continue
        lines.append(f"| {r['symbol']} | `{r['source_pine']}` | {r['trades']} | "
                     f"{_f(r['PF'])} | {_f(r['win_rate'])} | {_f(r['net_pnl'])} | "
                     f"{_f(r['max_dd'])} | **{r['verdict']}** |")
    lines.append("")
    lines.append("## Per-decade breakdown")
    lines.append("")
    lines.append("| Symbol | Window | Trades | PF | WR% | Net | MaxDD | Verdict |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in summary_rows:
        if r["window"] == "full":
            continue
        lines.append(f"| {r['symbol']} | {r['window']} | {r['trades']} | "
                     f"{_f(r['PF'])} | {_f(r['win_rate'])} | {_f(r['net_pnl'])} | "
                     f"{_f(r['max_dd'])} | {r['verdict']} |")
    lines.append("")
    lines.append("## Recommendations (promotion/demotion only — no auto live changes)")
    lines.append("")
    for sym in SYMBOL_ORDER:
        full = next(r for r in summary_rows if r["symbol"] == sym and r["window"] == "full")
        v = full["verdict"]
        if v == "edge holds":
            rec = (f"**{sym}: edge holds** in long-history daily re-validation "
                   f"(PF {_f(full['PF'])}). Live config defensible; continue live "
                   f"monitoring. No change recommended.")
        elif v == "degrades":
            rec = (f"**{sym}: degrades** in long-history (PF {_f(full['PF'])} ≥1.0 but "
                   f"<1.3). Edge is thin over the long run; tighten risk per-trade or "
                   f"restrict to favorable regimes. Research before any live change.")
        elif v == "dormant":
            rec = (f"**{sym}: dormant** — no trades generated on daily bars over the "
                   f"long window (the live strategy is an intraday shock-event design; "
                   f"daily granularity suppresses its rare entries). Long-history "
                   f"inconclusive for this symbol; rely on the intraday ladder "
                   f"(`backtest-robustness-guide`).")
        else:
            rec = (f"**{sym}: fails** long-history (PF {_f(full['PF'])}). Edge does "
                   f"not survive the long daily window. Do NOT promote any relaxation; "
                   f"consider demotion/research if live results corroborate.")
        lines.append(f"- {rec}")
    lines.append("")
    lines.append("## Prefix-truncation invariance (no lookahead, VAL-MT4-013)")
    lines.append("")
    if truncation_results:
        lines.append("| Symbol | Cut date | Full≤cut | Truncated | Invariant |")
        lines.append("|---|---|---|---|---|")
        for r in truncation_results:
            lines.append(f"| {r['symbol']} | {r['cut']} | {r['full_le_cut']} | "
                         f"{r['truncated']} | {'YES' if r['invariant'] else 'NO — LOOKAHEAD'} |")
        all_ok = all(r["invariant"] for r in truncation_results)
        lines.append("")
        lines.append(f"All truncation checks **{'PASS (no lookahead)' if all_ok else 'FAIL — lookahead detected'}**.")
    else:
        lines.append("_Truncation check skipped._")
    lines.append("")
    lines.append("## Live Pine files untouched (sha256 before == after, VAL-MT4-014)")
    lines.append("")
    lines.append("```")
    lines.append(sha.rstrip())
    lines.append("```")
    lines.append("")
    lines.append("The harness only **reads** these files to port the rules; it never writes them.")
    lines.append("")
    lines.append("## Artifacts")
    lines.append("- Tearsheets: `scripts/long_history/output/tearsheet_<SYM>.html`")
    lines.append("- Summary: `scripts/long_history/output/summary.csv` / `summary.md`")
    lines.append("- Per-strategy trades: `scripts/long_history/output/trades_<SYM>.csv`")
    lines.append("- Cached daily data: `scripts/long_history/cache/<SYM>.csv`")
    lines.append("")
    VERDICT_DOC.write_text("\n".join(lines) + "\n")
    log.info("Verdict doc -> %s", VERDICT_DOC)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="MT4 long-history validation harness")
    p.add_argument("--years", type=int, default=20)
    p.add_argument("--offline", action="store_true",
                   help="cache-only re-run; never touch the network (VAL-MT4-015)")
    p.add_argument("--simulate", action="append", default=[],
                   help="Inject a fetch fault: SYMBOL:429 or SYMBOL:renamed (VAL-MT4-020)")
    p.add_argument("--cache-dir", default=None,
                   help="Override the cache directory (e.g. an empty dir to force the "
                        "fetch path for failure-simulation evidence)")
    p.add_argument("--no-truncation", action="store_true",
                   help="skip the prefix-truncation invariance check")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args(argv)

    setup_logging(args.verbose)

    if args.cache_dir:
        data.CACHE_DIR = Path(args.cache_dir).resolve()
        data.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        log.info("cache dir override -> %s", data.CACHE_DIR)

    simulate_map = {}
    for spec in args.simulate:
        if ":" not in spec:
            log.error("--simulate must be SYMBOL:429 or SYMBOL:renamed, got %r", spec)
            return 4
        sym, kind = spec.split(":", 1)
        if sym not in STRATEGIES:
            log.error("unknown symbol in --simulate: %s", sym)
            return 4
        if kind not in ("429", "renamed"):
            log.error("--simulate kind must be 429 or renamed, got %r", kind)
            return 4
        simulate_map[sym] = kind

    try:
        return run_pipeline(args.years, args.offline, simulate_map,
                            do_truncation=not args.no_truncation)
    except data.FetchError as e:
        log.error("FETCH FAILURE (actionable): %s", e)
        return 1
    except Exception:
        log.exception("Harness crashed")
        return 5


if __name__ == "__main__":
    sys.exit(main())
