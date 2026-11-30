"""HSI Futures Signal — overnight gap, basis, and futures momentum factor.

Research basis (Phase 0, scripts/study_gap.py):
- HSI overnight gap (open / prev_close - 1) has statistically significant
  predictive power for same-day intraday return (Spearman IC = +0.0599, p=0.0028),
  forward 1d return (+0.0602, p=0.0027), and forward 4d return (+0.0435, p=0.0301).
- HSI futures trade during AHT (17:15-03:00 HKT) while cash HSI is frozen at 16:00:00.
- The overnight futures price serves as the primary leading indicator for the
  next cash open direction and magnitude, allowing the system to react BEFORE
  the cash open noise.

Signals computed:
1. Overnight Gap: (fut_last - cash_prev_close) / cash_prev_close
2. Basis: fut_last - cash_last (and rolling basis z-score)
3. 1-Hour Futures Momentum: return over the last ~1h of futures trading
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

try:
    from .logging_setup import get_logger
except ImportError:
    from hsi.logging_setup import get_logger

log = get_logger(__name__)

HKT = ZoneInfo("Asia/Hong_Kong")
DEFAULT_SNAPSHOTS_PATH = Path(__file__).resolve().parents[2] / "data" / "processed" / "hsif_snapshots.jsonl"


@dataclass
class FuturesSignal:
    prob_up: float              # 0.0 - 1.0, clamped [0.25, 0.75]
    overnight_gap_pct: float    # (fut_last / cash_prev_close - 1.0)
    basis_pts: float            # fut_last - cash_last
    basis_pct: float            # (fut_last - cash_last) / cash_last
    basis_z: float | None       # z-score vs recent basis history
    fut_ret_1h: float | None    # 1h futures return
    contract: str               # e.g. "HK.HSI2608"
    fut_last: float             # e.g. 25696.0
    cash_last: float            # e.g. 25698.49
    cash_prev_close: float      # e.g. 25495.07
    session: str                # "morning", "afternoon", "aht", etc.
    data_ok: bool


def _load_recent_snapshots(snapshots_path: Path, max_rows: int = 200) -> list[dict]:
    """Load the most recent N lines from the snapshots jsonl file."""
    if not snapshots_path.exists():
        return []
    try:
        lines = []
        with open(snapshots_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    lines.append(line)
        recent = lines[-max_rows:]
        records = [json.loads(l) for l in recent]
        return records
    except Exception as e:
        log.warning("load_futures_snapshots_failed", err=str(e))
        return []


def analyze_futures(
    client=None,
    snapshots_path: Path | None = None,
    live_snapshot: dict | None = None,
) -> FuturesSignal:
    """Analyze HSI futures and compute directional probability.

    client: Optional FutuClient. If provided and live_snapshot is None, fetches a fresh snapshot.
    snapshots_path: Path to hsif_snapshots.jsonl (defaults to data/processed/hsif_snapshots.jsonl).
    live_snapshot: Optional dict with snapshot data (e.g. from poll_futures.capture_snapshot).
    """
    path = snapshots_path or DEFAULT_SNAPSHOTS_PATH
    snapshots = _load_recent_snapshots(path)

    snap = live_snapshot
    if snap is None and client is not None:
        try:
            import importlib.util
            script_path = Path(__file__).resolve().parents[2] / "scripts" / "poll_futures.py"
            if script_path.exists():
                spec = importlib.util.spec_from_file_location("poll_futures", str(script_path))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    snap = mod.capture_snapshot(client)
        except Exception as e:
            log.info("direct_futures_snapshot_failed", err=str(e))

    # If no live snapshot, use the most recent persisted snapshot
    if snap is None and snapshots:
        snap = snapshots[-1]

    not_ok = FuturesSignal(
        prob_up=0.50,
        overnight_gap_pct=0.0,
        basis_pts=0.0,
        basis_pct=0.0,
        basis_z=None,
        fut_ret_1h=None,
        contract="",
        fut_last=0.0,
        cash_last=0.0,
        cash_prev_close=0.0,
        session="unknown",
        data_ok=False,
    )

    if not snap:
        return not_ok

    fut_last = float(snap.get("last", 0.0) or 0.0)
    cash_last = float(snap.get("cash_last", 0.0) or 0.0)
    cash_prev_close = float(snap.get("cash_prev_close", 0.0) or 0.0)
    contract = str(snap.get("code", ""))
    session = str(snap.get("session", "unknown"))

    if fut_last <= 100 or cash_prev_close <= 100:
        return not_ok

    # 1. Overnight Gap vs prior cash close
    overnight_gap_pct = (fut_last / cash_prev_close) - 1.0

    # 2. Basis (Futures vs Cash)
    basis_pts = fut_last - cash_last if cash_last > 0 else 0.0
    basis_pct = (fut_last - cash_last) / cash_last if cash_last > 0 else 0.0

    # 3. Rolling Basis Z-Score (from historical snapshots)
    basis_z = None
    if snapshots and len(snapshots) >= 10:
        recent_bases = []
        for s in snapshots:
            fl = s.get("last", 0)
            cl = s.get("cash_last", 0)
            if fl > 100 and cl > 100:
                recent_bases.append((fl - cl) / cl)
        if len(recent_bases) >= 10:
            s_series = pd.Series(recent_bases)
            mean_b = s_series.mean()
            std_b = s_series.std()
            if std_b > 1e-5:
                basis_z = float((basis_pct - mean_b) / std_b)

    # 4. 1-Hour Futures Momentum (look back ~4 snapshots of 15m)
    fut_ret_1h = None
    if snapshots and len(snapshots) >= 4:
        prev_snap = snapshots[-4]
        prev_fl = prev_snap.get("last", 0)
        if prev_fl > 100:
            fut_ret_1h = (fut_last / prev_fl) - 1.0

    # Normalization & Probability Mapping
    # Standard deviation of HSI daily gap is ~0.89% (from Phase 0 study).
    # Typical 1-sigma move is ~0.60% (60 bps).
    scale_gap = 0.0060
    scale_basis = 0.0040
    scale_1h = 0.0030

    # Primary term is the overnight gap (the leading information)
    gap_comp = math.tanh(overnight_gap_pct / scale_gap)
    basis_comp = math.tanh(basis_pct / scale_basis)
    m1h_comp = math.tanh(fut_ret_1h / scale_1h) if fut_ret_1h is not None else 0.0

    # Weighted composition
    # Gap: 60%, Basis: 25%, 1h Momentum: 15% (or 70/30 when 1h not available)
    if fut_ret_1h is not None:
        combined = 0.60 * gap_comp + 0.25 * basis_comp + 0.15 * m1h_comp
    else:
        combined = 0.70 * gap_comp + 0.30 * basis_comp

    # Map to probability: 0.50 +/- 0.22 * combined (bounded in [0.28, 0.72])
    prob_up = 0.50 + 0.22 * combined
    prob_up = max(0.25, min(0.75, prob_up))

    log.info(
        "futures_signal",
        contract=contract,
        fut_last=fut_last,
        cash_last=cash_last,
        cash_prev_close=cash_prev_close,
        gap_pct=round(overnight_gap_pct * 100, 3),
        basis_pts=round(basis_pts, 1),
        basis_z=round(basis_z, 2) if basis_z is not None else None,
        ret_1h=round(fut_ret_1h * 100, 3) if fut_ret_1h is not None else None,
        session=session,
        prob_up=round(prob_up, 4),
    )

    return FuturesSignal(
        prob_up=round(prob_up, 4),
        overnight_gap_pct=round(overnight_gap_pct, 5),
        basis_pts=round(basis_pts, 2),
        basis_pct=round(basis_pct, 5),
        basis_z=round(basis_z, 2) if basis_z is not None else None,
        fut_ret_1h=round(fut_ret_1h, 5) if fut_ret_1h is not None else None,
        contract=contract,
        fut_last=fut_last,
        cash_last=cash_last,
        cash_prev_close=cash_prev_close,
        session=session,
        data_ok=True,
    )


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from hsi.config import load_settings
    from hsi.client import FutuClient

    cfg = load_settings()
    env = cfg["env"]
    client = FutuClient(
        host=env["futu_host"],
        port=env["futu_port"],
        trade_password=env["futu_trade_pwd"],
        trd_env=env["futu_env"],
    )
    if client.ping():
        sig = analyze_futures(client)
        print("Live Futu Signal:")
        print(f"  Contract: {sig.contract}  Session: {sig.session}")
        print(f"  Futures: {sig.fut_last}  Cash: {sig.cash_last} (prev: {sig.cash_prev_close})")
        print(f"  Overnight Gap: {sig.overnight_gap_pct*100:+.2f}%  Basis: {sig.basis_pts:+.1f} pts ({sig.basis_pct*100:+.2f}%)")
        print(f"  Prob(Up): {sig.prob_up:.4f}  Data OK: {sig.data_ok}")
        client.close()
    else:
        print("Futu offline, analyzing from saved snapshots...")
        sig = analyze_futures()
        print(f"Saved Snapshots Signal: Prob(Up)={sig.prob_up:.4f} Gap={sig.overnight_gap_pct*100:+.2f}% OK={sig.data_ok}")
