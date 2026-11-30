#!/usr/bin/env python3
"""Train (or retrain) the HSI direction model — all horizons (7d, 10d, 14d, 28d).

Run: .venv/bin/python scripts/train_model.py [--force] [--horizons 7,10,14,28]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hsi.config import load_settings
from hsi.logging_setup import setup_logging, get_logger
from hsi.model import HSIMultiModel


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="retrain even if models are fresh")
    ap.add_argument("--horizons", type=str, default="7,10,14,28",
                    help="comma-separated prediction horizons in days (default: 7,10,14,28)")
    args = ap.parse_args()

    cfg = load_settings()
    setup_logging(cfg["logging"]["level"], cfg["logging"]["log_file"])
    log = get_logger("train")

    import pandas as pd
    hsi_path = Path(cfg["data"]["hsi_history_path"])
    if not hsi_path.exists():
        log.error("hsi_history_missing", path=str(hsi_path),
                  hint="run scripts/fetch_data.py first")
        return 1

    hsi_df = pd.read_parquet(hsi_path)
    log.info("hsi_loaded", rows=len(hsi_df),
             first=str(hsi_df["date"].iloc[0]), last=str(hsi_df["date"].iloc[-1]))

    horizons = [int(h.strip()) for h in args.horizons.split(",")]

    model_dir = Path(cfg["data"]["model_path"]).parent
    mm = HSIMultiModel(model_dir, horizons=horizons)
    all_metrics = mm.fit_or_load(hsi_df, retrain=args.force)

    # Log metrics summary
    print("\nMulti-Horizon Model Training Results:")
    print(f"{'Horizon':>8s}  {'N_train':>7s}  {'N_val':>6s}  {'Accuracy':>9s}  {'AUC':>7s}  {'LogLoss':>8s}")
    print("-" * 60)
    for h in sorted(all_metrics.keys()):
        m = all_metrics[h]
        auc_str = f"{m.get('val_auc', 0):.3f}" if m.get("val_auc") else "N/A"
        acc_str = f"{m.get('val_acc', 0):.3f}" if m.get("val_acc") is not None else "  N/A"
        ll = m.get("val_logloss")
        ll_str = f"{ll:.4f}" if ll is not None else "   N/A"
        usable = "✓" if m.get("usable", True) else "✗"
        reason = m.get("skip_reason", "")
        print(f"  {h:>4d}d   {m.get('train_n', 0):>7d}  {m.get('val_n', 0):>6d}  "
              f"{acc_str:>8s}  {auc_str:>7s}  {ll_str:>8s}  {usable}  {reason}")

    metrics_path = model_dir / "hsi_model.metrics.json"
    print(f"\nMetrics saved to {metrics_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
