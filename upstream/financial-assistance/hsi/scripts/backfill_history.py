#!/usr/bin/env python3
"""One-time / occasional HSI history backfill from yfinance.

Futu OpenD caps HK.800000 daily history at ~1 year (246 bars), which starves
model validation (val_n ~38). This fetches long-run ^HSI daily history from
yfinance and MERGE-FILLS the parquet: existing rows are preserved (Futu has
real turnover), and yfinance supplies only the OLDER dates not already present.

The result feeds the same data/raw/hsi_history.parquet consumed by train_model /
backtest, so the model pipeline is unchanged — just better-fed.

Schema: date, open, high, low, close, volume, turnover (turnover := volume proxy;
yfinance has no turnover field). Close prices match Futu to the cent on overlaps.

Usage:
  uv run python scripts/backfill_history.py [--years 10]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd

from hsi.config import load_settings


def fetch_yfinance_hsi(years: int) -> pd.DataFrame:
    import yfinance as yf
    raw = yf.download("^HSI", period=f"{years}y", interval="1d",
                      progress=False, auto_adjust=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = [c[0] for c in raw.columns]
    df = raw.rename(columns={
        "Open": "open", "High": "high", "Low": "low",
        "Close": "close", "Volume": "volume",
    })[["open", "high", "low", "close", "volume"]].copy()
    df.index.name = "date"
    df = df.reset_index()
    df["date"] = pd.to_datetime(df["date"]).dt.date
    # yfinance has no turnover; use volume as the activity proxy. Features only
    # use turnover via a normalized ratio, so the proxy preserves relative shape.
    df["turnover"] = df["volume"].fillna(0)
    return df.sort_values("date").reset_index(drop=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, default=10, help="years of history (default 10)")
    args = ap.parse_args()

    cfg = load_settings()
    out_path = Path(cfg["data"]["hsi_history_path"])

    existing = pd.read_parquet(out_path) if out_path.exists() else pd.DataFrame()
    existing_n = len(existing)
    existing_dates = set(pd.to_datetime(existing["date"]).dt.date) if existing_n else set()

    yf_df = fetch_yfinance_hsi(args.years)
    print(f"yfinance ^HSI: {len(yf_df)} rows "
          f"({yf_df['date'].iloc[0]} -> {yf_df['date'].iloc[-1]})")

    # Merge-FILL: only take yfinance rows for dates NOT already in the parquet,
    # so Futu's richer recent rows (real turnover) are preserved.
    new_rows = yf_df[~yf_df["date"].isin(existing_dates)]
    print(f"existing parquet: {existing_n} rows | new yfinance rows to add: {len(new_rows)}")

    if existing_n:
        merged = pd.concat([existing, new_rows[existing.columns]],
                           ignore_index=True)
    else:
        merged = new_rows
    merged = merged.drop_duplicates("date", keep="first").sort_values(
        "date").reset_index(drop=True)

    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Sanity: close prices should agree on the overlap (Futu vs yfinance).
    if existing_n and len(new_rows) == 0:
        # overlap check on a recent shared date
        ck = pd.to_datetime(existing["date"].dt.iloc[-1] if hasattr(existing["date"], "dt") else existing["date"].iloc[-1]).date()
        f_close = float(existing["close"].iloc[-1])
        y_row = yf_df[yf_df["date"] == ck]
        if not y_row.empty:
            print(f"overlap check @ {ck}: futu={f_close:.2f} yfinance={float(y_row['close'].iloc[0]):.2f}")

    merged.to_parquet(out_path, index=False)
    print(f"saved: {len(merged)} rows -> {out_path} "
          f"({merged['date'].iloc[0]} -> {merged['date'].iloc[-1]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
