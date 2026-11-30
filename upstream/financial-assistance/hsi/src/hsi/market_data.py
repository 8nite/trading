"""HSI data pipeline — fetch history + option chains, cache to parquet."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from .client import FutuClient
from .logging_setup import get_logger

log = get_logger(__name__)


def fetch_hsi_history(client: FutuClient, days: int, out_path: Path) -> pd.DataFrame:
    """Fetch HSI daily K-line. Merge-upsert onto existing history.

    Merge semantics (not full-replace): if the parquet already exists, new bars
    are concatenated and de-duplicated by date (keep last). This lets the frequent
    cron refresh the tail cheaply with a small `days` window while preserving a
    prior long backfill (run `fetch_data.py --days 1825` once to populate 5y).
    A full-replace here would truncate history back to `days` on every cron run.
    """
    df = client.hsi_history(days=days, ktype="K_DAY")
    if df.empty:
        log.warning("hsi_history_empty")
        return df
    df = df.rename(columns={
        "time_key": "date", "open": "open", "high": "high", "low": "low",
        "close": "close", "volume": "volume", "turnover": "turnover",
    })
    df["date"] = pd.to_datetime(df["date"]).dt.date
    df = df[["date", "open", "high", "low", "close", "volume", "turnover"]]
    df = df.sort_values("date").reset_index(drop=True)

    # Merge-upsert onto existing history.
    if out_path.exists():
        try:
            old = pd.read_parquet(out_path)
            old["date"] = pd.to_datetime(old["date"]).dt.date
            old = old[df.columns]
            merged = pd.concat([old, df], ignore_index=True)
            before = len(merged)
            df = merged.drop_duplicates("date", keep="last").sort_values(
                "date").reset_index(drop=True)
            log.info("hsi_history_merged", prior=len(old), fetched=len(df),
                     deduped=before - len(df))
        except Exception as e:
            log.warning("hsi_history_merge_failed_fallback_replace", err=str(e))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out_path, index=False)
    log.info("hsi_history_saved", rows=len(df), path=str(out_path))
    return df


def fetch_options_snapshot(
    client: FutuClient, target_expiries: list[str], out_path: Path
) -> pd.DataFrame:
    """Fetch option chain for given expiry dates (each span ≤ 30d)."""
    from futu import OptionDataFilter

    # Futu requires start/end span ≤ 30d; group consecutive dates
    target_expiries = sorted(set(target_expiries))
    rows: list[pd.DataFrame] = []
    for i in range(0, len(target_expiries), 1):
        start = target_expiries[i]
        end = target_expiries[i]  # 1-day window = single expiry
        try:
            df = client.hsi_option_chain(start=start, end=end)
            if not df.empty:
                df["fetched_at"] = pd.Timestamp.utcnow()
                rows.append(df)
        except Exception as e:
            log.warning("options_fetch_failed", start=start, end=end, err=str(e))
    if not rows:
        log.warning("options_chain_empty")
        return pd.DataFrame()
    out = pd.concat(rows, ignore_index=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(out_path, index=False)
    log.info("options_chain_saved", rows=len(out), path=str(out_path))
    return out
