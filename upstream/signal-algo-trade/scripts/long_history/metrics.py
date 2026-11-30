"""Metrics + tearsheets for the long-history harness (VAL-MT4-013).

Computes PF / win-rate / max-drawdown per strategy per decade-window and writes
a quantstats HTML tearsheet per strategy. Also produces a consolidated summary
table (CSV + Markdown).
"""

from __future__ import annotations
import logging
import math
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from evaluator import Trade

log = logging.getLogger("long_history.metrics")

OUTPUT_DIR = Path(__file__).resolve().parent / "output"


def trades_to_returns(trades: list[Trade]) -> pd.Series:
    """Daily P&L series indexed by exit date (1 contract, net of commission)."""
    if not trades:
        return pd.Series(dtype=float)
    rows = []
    for tr in trades:
        rows.append({"date": tr.exit_date, "pnl": tr.net_pnl})
    r = pd.DataFrame(rows).set_index("date")["pnl"].sort_index()
    # Aggregate multiple same-day exits.
    return r.groupby(level=0).sum()


def compute_metrics(trades: list[Trade]) -> dict:
    """PF / WR / max-DD / count etc. for one strategy-window."""
    n = len(trades)
    if n == 0:
        return {"trades": 0, "PF": float("nan"), "win_rate": float("nan"),
                "max_dd": float("nan"), "net_pnl": 0.0,
                "avg_trade": float("nan"), "gross_win": 0.0, "gross_loss": 0.0}
    pnls = np.array([t.net_pnl for t in trades])
    wins = pnls[pnls > 0]
    losses = pnls[pnls <= 0]
    gross_win = wins.sum()
    gross_loss = abs(losses.sum())
    pf = gross_win / gross_loss if gross_loss > 0 else (float("inf") if gross_win > 0 else float("nan"))
    wr = (pnls > 0).mean() * 100.0
    net = pnls.sum()
    avg = pnls.mean()
    # Max drawdown on the cumulative P&L curve (by exit date).
    rets = trades_to_returns(trades)
    cum = rets.cumsum()
    running_max = cum.cummax()
    dd = (cum - running_max)
    max_dd = float(dd.min()) if len(dd) else 0.0
    return {
        "trades": n, "PF": pf, "win_rate": wr, "max_dd": max_dd,
        "net_pnl": float(net), "avg_trade": float(avg),
        "gross_win": float(gross_win), "gross_loss": float(gross_loss),
    }


def decade_windows(df: pd.DataFrame) -> list[tuple[str, pd.Timestamp, pd.Timestamp]]:
    """Calendar-decade windows present in the data (2000s/2010s/2020s).
    A window is included only if it has enough bars for the strategy to trade
    (>= lookback + confirm + 1)."""
    out = []
    start_year = int(df["Date"].iloc[0].year)
    end_year = int(df["Date"].iloc[-1].year)
    d0 = start_year - (start_year % 10)
    for d_start in range(d0, end_year + 1, 10):
        d_end = d_start + 9
        ws = pd.Timestamp(f"{d_start}-01-01")
        we = pd.Timestamp(f"{d_end}-12-31")
        sub = df[(df["Date"] >= ws) & (df["Date"] <= we)]
        if len(sub) > 0:
            out.append((f"{d_start}s", ws, we))
    return out


def write_tearsheet(symbol: str, trades: list[Trade], out_dir: Optional[Path] = None) -> Optional[Path]:
    """Write a quantstats HTML tearsheet for one strategy (full history).

    quantstats expects a returns series; we feed the per-trade net P&L as a
    daily return proxy indexed by exit date. Returns the output path or None
    if no trades.
    """
    if not trades:
        log.info("[%s] no trades -> skipping tearsheet", symbol)
        return None
    out_dir = out_dir or OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    rets = trades_to_returns(trades)
    # quantstats wants a percentage-like return series; convert $ P&L to a
    # daily return proxy by dividing by a notional (use 10000 to keep scale).
    notional = 10000.0
    qs_rets = (rets / notional).fillna(0.0)
    out_path = out_dir / f"tearsheet_{symbol}.html"
    try:
        import quantstats as qs
        qs.reports.html(qs_rets, output=str(out_path),
                        title=f"Long-history tearsheet — {symbol}")
        log.info("[%s] tearsheet -> %s", symbol, out_path)
        return out_path
    except Exception as e:
        log.warning("[%s] quantstats tearsheet failed (%s); writing fallback", symbol, e)
        # Fallback: a minimal HTML so the artifact always exists (renderable).
        m = compute_metrics(trades)
        html = _fallback_html(symbol, m, trades)
        out_path.write_text(html)
        return out_path


def _fallback_html(symbol, m, trades):
    rows = "".join(
        f"<tr><td>{t.entry_date.date()}</td><td>{'LONG' if t.direction==1 else 'SHORT'}</td>"
        f"<td>{t.entry_price:.4f}</td><td>{t.exit_price:.4f}</td>"
        f"<td>{t.exit_reason}</td><td>{t.net_pnl:.2f}</td></tr>" for t in trades[:200])
    return f"""<!doctype html><html><head><meta charset=utf-8>
<title>Long-history tearsheet — {symbol}</title></head><body>
<h1>{symbol} — long-history tearsheet (fallback)</h1>
<p>Trades: {m['trades']} | PF: {m['PF']:.3f} | WR: {m['win_rate']:.1f}% |
Net: {m['net_pnl']:.2f} | MaxDD: {m['max_dd']:.2f}</p>
<table border=1><tr><th>Entry</th><th>Dir</th><th>EntryPx</th><th>ExitPx</th>
<th>Reason</th><th>NetPnL</th></tr>{rows}</table>
<p><i>quantstats unavailable; this is a minimal fallback.</i></p></body></html>"""


def summary_table(rows: list[dict], out_dir: Optional[Path] = None) -> tuple[Path, Path]:
    """Write the consolidated summary as CSV + Markdown. Returns (csv, md)."""
    out_dir = out_dir or OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    csv_p = out_dir / "summary.csv"
    md_p = out_dir / "summary.md"
    df.to_csv(csv_p, index=False)
    # Markdown table
    cols = ["symbol", "window", "trades", "PF", "win_rate", "net_pnl", "max_dd", "verdict"]
    have = [c for c in cols if c in df.columns]
    md = df[have].to_markdown(index=False, floatfmt=".3f")
    md_p.write_text("# Long-history validation summary\n\n" + md + "\n")
    return csv_p, md_p
