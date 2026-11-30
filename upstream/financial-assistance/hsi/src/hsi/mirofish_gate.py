"""Paper-only MiroFish rehearsal gate for new HSI option entries.

The gate consumes the producer's provenance-complete ``runs.jsonl`` rows.  A
missing, malformed, synthetic, stale, partial, future, or wrong-session run is
neutral (factor 1.0).  Valid risk-off/high-volatility runs shrink larger sleeves;
the decision layer blocks entries when the resulting whole-contract size is zero.
Exits never call this gate.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .economic_calendar import is_hk_trading_day

SCHEMA_VERSION = "hsi-mirofish-rehearsal/v1"
HKT = ZoneInfo("Asia/Hong_Kong")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass
class MirofishGateResult:
    factor: float = 1.0
    applied: bool = False
    detail: str = ""
    run_id: str | None = None
    project_id: str | None = None
    simulation_id: str | None = None
    seed_sha256: str | None = None
    run_session: str | None = None
    target_session: str | None = None
    generated_at: str | None = None
    bypassed: bool = False

    def as_dict(self) -> dict:
        return {
            "status": "applied" if self.applied else "bypassed" if self.bypassed else "neutral",
            "factor": self.factor,
            "applied": self.applied,
            "bypassed": self.bypassed,
            "detail": self.detail,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "simulation_id": self.simulation_id,
            "seed_sha256": self.seed_sha256,
            "run_session": self.run_session,
            "target_session": self.target_session,
            "generated_at": self.generated_at,
        }


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _finite_number(value: object, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and low <= number <= high else None


def _next_hk_session(ts: datetime) -> date:
    """First regular HK session not already under way at ``ts``."""
    local = ts.astimezone(HKT)
    day = local.date()
    if local.time() >= time(9, 15):
        day += timedelta(days=1)
    while not is_hk_trading_day(day):
        day += timedelta(days=1)
    return day


def load_latest_verdict(runs_path: str | Path) -> dict | None:
    """Return the newest runs.jsonl row when it carries a verdict.

    Invalid newest rows are deliberately not skipped: falling back to an older
    verdict would let a failed or partial rehearsal silently influence a trade.
    """
    p = Path(os.path.expanduser(str(runs_path)))
    if not p.exists():
        return None
    latest: dict | None = None
    try:
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    return None
                if not isinstance(row, dict):
                    return None
                latest = row
    except OSError:
        return None
    return latest if latest is not None and isinstance(latest.get("verdict"), dict) else None


def _provenance(row: dict) -> dict:
    seed = row.get("seed")
    if not isinstance(seed, dict):
        seed = {}
    return {
        "run_id": row.get("run_id"),
        "project_id": row.get("project_id"),
        "simulation_id": row.get("simulation_id"),
        "seed_sha256": seed.get("sha256"),
        "run_session": row.get("run_session"),
        "target_session": row.get("target_session"),
        "generated_at": row.get("generated_at"),
    }


def _neutral(detail: str, row: dict | None = None) -> MirofishGateResult:
    return MirofishGateResult(detail=detail, **(_provenance(row) if row else {}))


def _cfg_number(cfg: dict, key: str, default: float) -> float | None:
    raw = cfg.get(key, default)
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def evaluate_mirofish_gate(
    cfg: dict | None,
    *,
    mode: str | None = None,
    now: datetime | None = None,
    force: bool = False,
) -> MirofishGateResult:
    """Validate one current-session rehearsal and return its sizing factor.

    ``mode`` must explicitly be SIMULATE/PAPER.  ``force`` bypasses an otherwise
    valid reduction and is preserved in the returned attribution.
    """
    cfg = cfg or {}
    if not cfg.get("enabled", False):
        return MirofishGateResult(detail="disabled")

    selected_mode = mode if mode is not None else cfg.get("mode")
    if not isinstance(selected_mode, str) or selected_mode.upper() not in {"SIMULATE", "PAPER"}:
        return _neutral("paper/SIMULATE mode required")

    max_age_h = _cfg_number(cfg, "max_age_hours", 20)
    panic_thr = _cfg_number(cfg, "panic_threshold", 0.6)
    neg_sent = _cfg_number(cfg, "neg_sentiment", -0.4)
    risk_factor = _cfg_number(cfg, "risk_off_factor", 0.5)
    high_vol_factor = _cfg_number(cfg, "high_vol_factor", 0.7)
    min_conf = _cfg_number(cfg, "min_confidence", 0.6)
    if None in (max_age_h, panic_thr, neg_sent, risk_factor, high_vol_factor, min_conf):
        return _neutral("invalid gate config")
    if max_age_h < 0:
        return _neutral("invalid max_age_hours")
    panic_thr = max(0.0, min(1.0, panic_thr))
    neg_sent = max(-1.0, min(1.0, neg_sent))
    risk_factor = max(0.0, min(1.0, risk_factor))
    high_vol_factor = max(0.0, min(1.0, high_vol_factor))
    min_conf = max(0.6, min(1.0, min_conf))

    if now is None:
        now_hkt = datetime.now(HKT)
    elif now.tzinfo is None:
        now_hkt = now.replace(tzinfo=HKT)
    else:
        now_hkt = now.astimezone(HKT)
    now_utc = now_hkt.astimezone(timezone.utc)

    row = load_latest_verdict(cfg.get("runs_path", "~/.mirofish/runs.jsonl"))
    if row is None:
        return _neutral("no verdict file")
    if row.get("schema_version") != SCHEMA_VERSION:
        return _neutral("invalid schema_version", row)
    if row.get("status") != "ok":
        return _neutral(f"status={row.get('status')!r}", row)
    if not isinstance(row.get("errors"), list) or row.get("errors"):
        return _neutral("run has errors", row)
    if row.get("synthetic") is not False:
        return _neutral("synthetic/dry-run run", row)
    if row.get("decision_grade") is not True or row.get("dashboard_delivered") is not True:
        return _neutral("run not delivered/decision-grade", row)
    if not isinstance(row.get("run_id"), str) or not row["run_id"]:
        return _neutral("invalid run_id", row)
    for key in ("project_id", "simulation_id"):
        if not isinstance(row.get(key), str) or not row[key]:
            return _neutral(f"invalid {key}", row)

    run_session = _date(row.get("run_session"))
    target_session = _date(row.get("target_session"))
    ts = _parse_ts(row.get("generated_at"))
    if run_session is None or target_session is None or ts is None:
        return _neutral("invalid session/timestamp", row)
    if ts.astimezone(HKT).date() != run_session:
        return _neutral("run_session does not match generated_at", row)
    if "date" in row and row["date"] != run_session.isoformat():
        return _neutral("legacy date does not match run_session", row)
    if target_session != _next_hk_session(ts):
        return _neutral("target_session is not the next HK session", row)
    if not is_hk_trading_day(now_hkt.date()) or target_session != now_hkt.date():
        return _neutral("target_session is not the current HK trading session", row)

    age_h = (now_utc - ts).total_seconds() / 3600.0
    if age_h < 0:
        return _neutral("future generated_at", row)
    if age_h > max_age_h:
        return _neutral(f"stale verdict ({age_h:.1f}h > {max_age_h:.0f}h)", row)

    seed = row.get("seed")
    if not isinstance(seed, dict):
        return _neutral("missing seed provenance", row)
    seed_hash = seed.get("sha256")
    if not isinstance(seed_hash, str) or not SHA256_RE.fullmatch(seed_hash):
        return _neutral("invalid seed sha256", row)
    if not _positive_int(seed.get("bytes")):
        return _neutral("invalid seed bytes", row)
    if seed.get("stale_seed") is not False:
        return _neutral("stale seed", row)

    progress = row.get("run")
    if not isinstance(progress, dict) or progress.get("runner_status") != "completed":
        return _neutral("simulation not completed", row)
    if not _positive_int(progress.get("rounds")) or not _positive_int(progress.get("actions")):
        return _neutral("simulation has no rounds/actions", row)

    verdict = row.get("verdict") or {}
    sentiment = _finite_number(verdict.get("sentiment"), -1.0, 1.0)
    panic = _finite_number(verdict.get("panic"), 0.0, 1.0)
    confidence = _finite_number(verdict.get("confidence"), 0.0, 1.0)
    volatility = verdict.get("volatility")
    summary = verdict.get("summary")
    if None in (sentiment, panic, confidence) or volatility not in {"low", "normal", "high"}:
        return _neutral("invalid verdict numbers/volatility", row)
    if not isinstance(summary, str) or not summary or len(summary) > 200:
        return _neutral("invalid verdict summary", row)
    if confidence < min_conf:
        return _neutral(f"low confidence ({confidence:.2f} < {min_conf:.2f})", row)

    provenance = _provenance(row)
    triggered = panic >= panic_thr or sentiment <= neg_sent
    factor = risk_factor if triggered else high_vol_factor if volatility == "high" else 1.0
    detail = (
        f"risk_off: panic={panic:.2f} sentiment={sentiment:.2f} age={age_h:.1f}h"
        if triggered else
        f"high-vol regime (conf={confidence:.2f}) age={age_h:.1f}h"
        if volatility == "high" else
        f"calm (panic={panic:.2f} age={age_h:.1f}h)"
    )
    if force and factor < 1.0:
        return MirofishGateResult(
            factor=1.0, applied=False, bypassed=True,
            detail=f"--force bypass: {detail} factor={factor:.2f}", **provenance,
        )
    if factor >= 1.0:
        return _neutral(f"{detail}; factor={factor:.2f}", row)
    return MirofishGateResult(
        factor=factor, applied=True, detail=f"{detail} factor={factor:.2f}", **provenance,
    )
