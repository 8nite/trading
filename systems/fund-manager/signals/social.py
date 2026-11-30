"""Social overlay for the FM signal engine (SVC from the trading dashboard).

Reads the dashboard's StockTwits SVC snapshot (`/api/social/summary`, key-gated
with the shared INGEST key) and applies a post-aggregation overlay on top of the
0.50·fund + 0.20·news + 0.30·tech weighted score. The core formula is untouched;
this is an execution-stage overlay, mirrored on the thesis-tracker sell overlay.

Rules (all gated by SOCIAL_OVERLAY=1, default OFF):
- crowd flag (extreme polarity + ≥5× volume = fade risk) → BLOCK new BUYs
- spike (≥3× volume) with SVC > 0 → final_score += 0.05
- spike with SVC < 0 → final_score -= 0.05

Every evaluation is appended to logs/decision-traces.jsonl (host-local, durable)
and POSTed to the dashboard /api/ingest/decision-trace (Mongo) so each trade is
attributable to its exact input vector for fine-tuning.

Env: SOCIAL_OVERLAY (default 0), DASHBOARD_URL, INGEST_API_KEY (loaded from .env).
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from db.log_setup import get_logger

log = get_logger(__name__)

DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "https://trading-dashboard.nexvision.cc")
INGEST_KEY = os.environ.get("INGEST_API_KEY", "")
ENABLED = os.environ.get("SOCIAL_OVERLAY", "0") == "1"
BOOST = float(os.environ.get("SOCIAL_BOOST", "0.05"))
TRACE_FILE = Path(__file__).resolve().parent.parent / "logs" / "decision-traces.jsonl"

_cache = {"ts": 0.0, "data": None, "ttl": 600.0}


def fetch_summary() -> dict:
    """Ticker → {svc, polarity, volumeChange, spike, crowd} with 10m TTL."""
    now = time.monotonic()
    if _cache["data"] is not None and (now - _cache["ts"]) < _cache["ttl"]:
        return _cache["data"]
    data = {}
    try:
        req = urllib.request.Request(
            f"{DASHBOARD_URL}/api/social/summary",
            headers={"x-api-key": INGEST_KEY},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            payload = json.loads(r.read().decode("utf-8"))
        for t in payload.get("tickers", []):
            sym = t.get("symbol")
            if sym:
                data[sym] = {
                    "svc": t.get("svc"),
                    "polarity": t.get("polarity"),
                    "volumeChange": t.get("volumeChange"),
                    "spike": bool(t.get("spike")),
                    "crowd": bool(t.get("crowd")),
                }
    except Exception as e:
        log.warning(f"social summary fetch failed (non-fatal): {e}")
    _cache["ts"] = now
    _cache["data"] = data
    return data


def evaluate(ticker: str, final_score: float) -> tuple[float, dict | None, str | None]:
    """Apply the overlay. Returns (adjusted_score, social_row, block_reason)."""
    if not ENABLED:
        return final_score, None, None
    row = fetch_summary().get(ticker)
    if not row:
        return final_score, None, None
    if row["crowd"]:
        return final_score, row, "crowd-fade-risk"
    if row["spike"] and row["svc"] is not None:
        if row["svc"] > 0:
            return round(final_score + BOOST, 4), row, None
        if row["svc"] < 0:
            return round(final_score - BOOST, 4), row, None
    return final_score, row, None


def trace_line(system: str, symbol: str, decision: str, reason: str,
               inputs: dict, config: dict, outcome_ref: str | None = None) -> None:
    """Append one decision-input vector to the host JSONL + dashboard Mongo."""
    rec = {
        "id": f"fm-{system}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{symbol}-{int(time.time() * 1000) % 10000}",
        "ts": datetime.now(timezone.utc).isoformat(),
        "system": system,
        "symbol": symbol,
        "decision": decision,
        "reason": reason,
        "inputs": inputs,
        "config": config,
        "outcome_ref": outcome_ref,
        "outcome": None,
    }
    try:
        TRACE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with TRACE_FILE.open("a") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception as e:
        log.debug(f"trace jsonl write failed (non-fatal): {e}")
    try:
        body = json.dumps({"traces": [rec]}).encode("utf-8")
        req = urllib.request.Request(
            f"{DASHBOARD_URL}/api/ingest/decision-trace",
            data=body,
            headers={"Content-Type": "application/json", "x-api-key": INGEST_KEY},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10):
            pass
    except Exception as e:
        log.debug(f"trace push failed (non-fatal): {e}")
