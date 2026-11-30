"""Equity Curve & Regime-Conditional Performance Report

Generates a unified report combining:
- Max drawdown (peak-to-trough)
- Sharpe, Sortino, VaR (existing in risk.py)
- Equity curve sparkline (ASCII for Telegram)
- Performance broken down by macro regime (links FRED context to equity snapshots)

The killer feature is `compute_regime_conditional_metrics` — answers
"Did our strategy actually work in different macro regimes?" by joining
each risk_snapshot with the macro_regime field captured at snapshot time.

Usage:
    from execution.equity_report import build_equity_report
    report = build_equity_report(days=90)
    print(report["text_summary"])
    print(report["sparkline"])
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.log_setup import get_logger
from execution.risk import (
    compute_equity_curve,
    compute_max_drawdown,
    compute_regime_conditional_metrics,
    compute_sharpe_ratio,
    compute_sortino_ratio,
    compute_var,
    format_equity_sparkline,
    load_historical_equities,
    get_account,
)

log = get_logger(__name__)


def build_equity_report(days: int = 90) -> dict:
    """Build a unified equity + regime report.

    Returns a dict with structured data + text summary + ASCII sparkline.
    Suitable for embedding in system reviews and Telegram daily reports.
    """
    # Pull equity series (just the numbers, for ratio calculations)
    equities = load_historical_equities(days=days)
    # Pull full curve with regime tagging (for sparkline + regime breakdown)
    curve = compute_equity_curve(days=days, include_regime=True)

    # Account snapshot for current state
    try:
        account = get_account()
        current_equity = account["equity"]
    except Exception:
        current_equity = equities[-1] if equities else 0.0

    # Core risk metrics
    max_dd = compute_max_drawdown(equities)
    sharpe = compute_sharpe_ratio(equities) if equities else None
    sortino = compute_sortino_ratio(equities) if equities else None
    var_95 = compute_var(equities, 0.95, "parametric") if equities else None
    var_99 = compute_var(equities, 0.99, "parametric") if equities else None

    # Regime-conditional metrics (the killer feature)
    regime_metrics = compute_regime_conditional_metrics(days=days)

    # ASCII sparkline
    sparkline = format_equity_sparkline(curve, width=40) if curve else "(no data)"

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "period_days": days,
        "data_points": len(equities),
        "current_equity": round(current_equity, 2),
        "max_drawdown": max_dd,
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "var_95": var_95,
        "var_99": var_99,
        "regime_metrics": regime_metrics,
        "sparkline": sparkline,
        "text_summary": _format_text_summary(
            current_equity=current_equity,
            equities=equities,
            max_dd=max_dd,
            sharpe=sharpe,
            sortino=sortino,
            var_95=var_95,
            regime_metrics=regime_metrics,
            sparkline=sparkline,
        ),
    }
    return report


def _format_text_summary(
    current_equity: float,
    equities: list[float],
    max_dd: dict,
    sharpe: float | None,
    sortino: float | None,
    var_95: dict | None,
    regime_metrics: dict,
    sparkline: str,
) -> str:
    """Format the report as a multi-section text block."""
    lines = []
    lines.append("=" * 60)
    lines.append("EQUITY & RISK REPORT")
    lines.append("=" * 60)
    lines.append(f"Current equity: ${current_equity:,.2f}")
    if equities and len(equities) >= 2:
        first = equities[0]
        if first > 0:
            period_return = (current_equity - first) / first * 100
            sign = "+" if period_return >= 0 else ""
            lines.append(f"Period return:   {sign}{period_return:.2f}%  (over {len(equities)} snapshots)")
    lines.append("")

    # Risk metrics
    lines.append("RISK METRICS")
    lines.append("-" * 60)
    if sharpe is not None:
        lines.append(f"Sharpe ratio:    {sharpe:.2f}")
    if sortino is not None:
        lines.append(f"Sortino ratio:   {sortino:.2f}")
    if max_dd:
        lines.append(f"Max drawdown:    -{max_dd.get('max_dd_pct', 0):.2f}%  "
                     f"(${max_dd.get('max_dd_dollar', 0):,.2f})")
        lines.append(f"Current DD:      -{max_dd.get('current_dd_pct', 0):.2f}%")
    if var_95:
        lines.append(f"VaR (95%):       {var_95.get('var_pct', 0):.2f}%  "
                     f"(${var_95.get('var_dollar', 0):,.2f})")
    if var_95 and len(var_95) > 4 and "current_equity" in var_95:
        lines.append(f"  (of ${var_95['current_equity']:,.2f} current equity)")
    lines.append("")

    # Regime-conditional
    if regime_metrics:
        lines.append("PERFORMANCE BY MACRO REGIME")
        lines.append("-" * 60)
        lines.append(f"{'Regime':<14} {'N':>4} {'Return%':>9} {'Sharpe':>8} {'MaxDD%':>8} {'Vol%':>7}")
        lines.append("-" * 60)
        for regime, m in sorted(regime_metrics.items(), key=lambda x: -x[1].get("n_snapshots", 0)):
            sign = "+" if m["total_return_pct"] >= 0 else ""
            lines.append(
                f"{regime:<14} {m['n_snapshots']:>4} "
                f"{sign}{m['total_return_pct']:>8.2f}% "
                f"{m['sharpe_ratio']:>8.2f} "
                f"-{m['max_dd_pct']:>7.2f}% "
                f"{m['volatility_pct']:>7.2f}"
            )
        lines.append("")
    else:
        lines.append("PERFORMANCE BY MACRO REGIME")
        lines.append("-" * 60)
        lines.append("(no regime-tagged snapshots in window — need >= 2 days of data)")
        lines.append("")

    # Sparkline
    lines.append("EQUITY CURVE")
    lines.append("-" * 60)
    for line in sparkline.split("\n"):
        lines.append(line)
    lines.append("")
    lines.append("=" * 60)

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Standalone CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Generate equity & regime report")
    parser.add_argument("--days", type=int, default=90, help="Lookback window in days")
    parser.add_argument("--json", action="store_true", help="Output as JSON (no formatting)")
    args = parser.parse_args()

    report = build_equity_report(days=args.days)

    if args.json:
        import json
        # Drop the sparkline from JSON output (it has newlines) and use only the structured data
        out = {k: v for k, v in report.items() if k != "text_summary"}
        print(json.dumps(out, indent=2, default=str))
    else:
        print(report["text_summary"])
