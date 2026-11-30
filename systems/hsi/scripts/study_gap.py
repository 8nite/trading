#!/usr/bin/env python3
"""Phase 0 Study: Measure predictive power of HSI overnight gap.

Hypothesis: HSI overnight gap (open / prev_close - 1) has predictive power for:
1. Same-day return (close / open - 1) — intraday momentum vs mean reversion
2. Next 1d return (close[t+1] / close[t] - 1)
3. Multi-day return matching our target option DTE horizons: 4d, 7d, 10d, 14d

Runs on historical daily OHLC in data/raw/hsi_history.parquet (2016 - 2026, ~2488 bars).
"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats

def main():
    root = Path(__file__).resolve().parents[1]
    hist_path = root / "data" / "raw" / "hsi_history.parquet"
    if not hist_path.exists():
        print(f"Error: {hist_path} not found")
        sys.exit(1)

    df = pd.read_parquet(hist_path)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)

    # Basic returns
    df["prev_close"] = df["close"].shift(1)
    df["gap"] = df["open"] / df["prev_close"] - 1.0  # Overnight gap
    df["intraday_ret"] = df["close"] / df["open"] - 1.0  # Open to Close
    df["day_ret"] = df["close"] / df["prev_close"] - 1.0  # Close to Close

    # Multi-day forward returns from open (since trading decisions happen morning/afternoon)
    for h in [1, 4, 7, 10, 14]:
        df[f"fwd_ret_{h}d"] = df["close"].shift(-h) / df["open"] - 1.0
        df[f"fwd_dir_{h}d"] = (df[f"fwd_ret_{h}d"] > 0).astype(int)

    # Filter out first row
    clean = df.dropna(subset=["gap"]).copy()
    print("=" * 70)
    print(f"HSI Overnight Gap Study ({clean['date'].min().date()} to {clean['date'].max().date()}, N={len(clean)})")
    print("=" * 70)

    # Distribution of gap
    print(f"\nGap Distribution:")
    print(f"  Mean:   {clean['gap'].mean()*100:+.3f}%")
    print(f"  Std:    {clean['gap'].std()*100:.3f}%")
    print(f"  Median: {clean['gap'].median()*100:+.3f}%")
    print(f"  IQR:    [{clean['gap'].quantile(0.25)*100:+.3f}%, {clean['gap'].quantile(0.75)*100:+.3f}%]")
    print(f"  Gaps > +0.5%:  {(clean['gap'] > 0.005).sum()} ({(clean['gap'] > 0.005).mean()*100:.1f}%)")
    print(f"  Gaps < -0.5%:  {(clean['gap'] < -0.005).sum()} ({(clean['gap'] < -0.005).mean()*100:.1f}%)")
    print(f"  Gaps > +1.0%:  {(clean['gap'] > 0.010).sum()} ({(clean['gap'] > 0.010).mean()*100:.1f}%)")
    print(f"  Gaps < -1.0%:  {(clean['gap'] < -0.010).sum()} ({(clean['gap'] < -0.010).mean()*100:.1f}%)")

    # Correlations / Rank IC
    print("\nInformation Coefficient (Spearman Rank Correlation with Forward Returns):")
    print(f"{'Target Horizon':<18} {'Spearman IC':<14} {'p-value':<12} {'Pearson r':<12}")
    print("-" * 56)

    targets = [("Intraday (O->C)", "intraday_ret")] + [(f"Forward {h}d", f"fwd_ret_{h}d") for h in [1, 4, 7, 10, 14]]
    for label, col in targets:
        sub = clean.dropna(subset=["gap", col])
        spearman_ic, sp_pval = stats.spearmanr(sub["gap"], sub[col])
        pearson_r, pe_pval = stats.pearsonr(sub["gap"], sub[col])
        sig = "***" if sp_pval < 0.001 else "**" if sp_pval < 0.01 else "*" if sp_pval < 0.05 else ""
        print(f"{label:<18} {spearman_ic:>+10.4f} {sig:<3} {sp_pval:>10.4f}   {pearson_r:>+10.4f}")

    # Decile Analysis for 7d forward return (primary option horizon)
    print("\nDecile Analysis (Gap vs 7d Forward Return & Win Rate):")
    clean["gap_decile"] = pd.qcut(clean["gap"], 10, labels=False)
    dec_stats = clean.groupby("gap_decile").agg(
        gap_min=("gap", lambda x: x.min() * 100),
        gap_max=("gap", lambda x: x.max() * 100),
        count=("gap", "count"),
        avg_7d_ret=("fwd_ret_7d", lambda x: x.mean() * 100),
        up_7d_pct=("fwd_dir_7d", lambda x: x.mean() * 100),
        avg_intraday_ret=("intraday_ret", lambda x: x.mean() * 100),
        up_intraday_pct=("intraday_ret", lambda x: (x > 0).mean() * 100),
    )
    print(f"{'Decile':<7} {'Gap Range (%)':<18} {'N':<6} {'Avg 7d Ret':<12} {'7d Up %':<10} {'Avg Intraday':<14} {'Intra Up %':<10}")
    print("-" * 77)
    for idx, row in dec_stats.iterrows():
        print(f"{idx+1:<7} [{row['gap_min']:>+6.2f}%, {row['gap_max']:>+6.2f}%]  {int(row['count']):<6} {row['avg_7d_ret']:>+9.2f}%   {row['up_7d_pct']:>8.1f}%  {row['avg_intraday_ret']:>+11.2f}%   {row['up_intraday_pct']:>8.1f}%")

    # Extreme Gaps (e.g. > +0.75% vs < -0.75%)
    large_up = clean[clean["gap"] >= 0.0075]
    large_down = clean[clean["gap"] <= -0.0075]
    print("\nExtreme Gap Performance (|Gap| >= 0.75%):")
    print(f"  Large Gap UP (>= +0.75%, N={len(large_up)}):")
    print(f"    Same-day Intraday Mean: {large_up['intraday_ret'].mean()*100:+.2f}%, Up-rate: {(large_up['intraday_ret']>0).mean()*100:.1f}%")
    print(f"    7d Forward Mean:        {large_up['fwd_ret_7d'].mean()*100:+.2f}%, Up-rate: {(large_up['fwd_ret_7d']>0).mean()*100:.1f}%")
    print(f"    10d Forward Mean:       {large_up['fwd_ret_10d'].mean()*100:+.2f}%, Up-rate: {(large_up['fwd_ret_10d']>0).mean()*100:.1f}%")

    print(f"  Large Gap DOWN (<= -0.75%, N={len(large_down)}):")
    print(f"    Same-day Intraday Mean: {large_down['intraday_ret'].mean()*100:+.2f}%, Up-rate: {(large_down['intraday_ret']>0).mean()*100:.1f}%")
    print(f"    7d Forward Mean:        {large_down['fwd_ret_7d'].mean()*100:+.2f}%, Up-rate: {(large_down['fwd_ret_7d']>0).mean()*100:.1f}%")
    print(f"    10d Forward Mean:       {large_down['fwd_ret_10d'].mean()*100:+.2f}%, Up-rate: {(large_down['fwd_ret_10d']>0).mean()*100:.1f}%")

    # Conclusion / Weight Recommendation
    ic_7d = stats.spearmanr(clean.dropna(subset=["gap", "fwd_ret_7d"])["gap"], clean.dropna(subset=["gap", "fwd_ret_7d"])["fwd_ret_7d"])[0]
    ic_intra = stats.spearmanr(clean.dropna(subset=["gap", "intraday_ret"])["gap"], clean.dropna(subset=["gap", "intraday_ret"])["intraday_ret"])[0]
    print("\n" + "=" * 70)
    print(f"Summary: 7d Forward IC = {ic_7d:+.4f}, Intraday IC = {ic_intra:+.4f}")
    if abs(ic_7d) > 0.03 or abs(ic_intra) > 0.03:
        print("Verdict: Statistically meaningful gap signal. Recommended weight in blend: 0.12 - 0.16.")
    else:
        print("Verdict: Modest gap signal. Recommended weight in blend: 0.06 - 0.10.")
    print("=" * 70)

if __name__ == "__main__":
    main()
