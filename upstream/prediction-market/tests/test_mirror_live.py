"""Offline mirror replay: DST-safe gates and fractional VWAP prices."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_replay_uses_fractional_vwap_and_winter_et(tmp_path):
    wid = "btc-updown-5m-1793624340"  # 2026-11-02 12:59:00Z
    fills = [{
        "kind": "TAKER", "side": "BUY", "window_id": wid,
        "token_id": "winner", "price_cents": 51.2, "size": 5,
        "fee_usd": 0.0, "gas_usd": 0.0, "ts": 1793624400.0,
    }]
    fill_path = tmp_path / "fills.json"
    gamma_path = tmp_path / "gamma.json"
    fill_path.write_text(json.dumps(fills))
    gamma_path.write_text(json.dumps({wid: "winner"}))
    env = dict(os.environ)
    env["ENGINE_LIVE_TAKER_MAX_PRICE_CENTS"] = "60"
    env["HTTP_PROXY"] = "http://18.166.252.24:8888"
    env["HTTPS_PROXY"] = "http://18.166.252.24:8888"
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "mirror_live.py"),
         "--fills", str(fill_path), "--gamma-cache", str(gamma_path),
         "--draws", "1", "--kill-rate", "0"],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=30,
        check=True,
    )
    # 5 winning shares pay $5; 5 @ 51.2c cost $2.56, not $2.55.
    assert "no-kill pnl=$2.44" in out.stdout
    assert "skip_off_hours" not in out.stdout
